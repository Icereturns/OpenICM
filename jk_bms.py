from __future__ import annotations

import logging
import struct
import threading
from typing import Any, Dict, List, Tuple

from openicm.bms.base import BMSDriver, BMSTelemetry
from openicm.drivers.base import AlarmItem

logger = logging.getLogger("openicm.bms.jk")

try:
    import serial
except ImportError:
    serial = None  # type: ignore

# JK BMS RS485 Read-All request frame (standard 21 bytes)
JK_READ_ALL_CMD = bytes.fromhex("4E5700130000000006030000000000006800000129")

JK_ALARM_BITS: Dict[int, Tuple[str, str, str]] = {
    0: ("JK_LOW_CAP", "warning", "Low capacity alarm"),
    1: ("JK_MOS_OT", "fault", "Power MOSFET over-temperature"),
    2: ("JK_CHG_OV", "fault", "Charging over-voltage"),
    3: ("JK_DIS_UV", "fault", "Discharging under-voltage"),
    4: ("JK_BATT_OT", "fault", "Battery over-temperature"),
    5: ("JK_CHG_OC", "fault", "Charging over-current"),
    6: ("JK_DIS_OC", "fault", "Discharging over-current"),
    7: ("JK_CELL_DIFF", "warning", "Cell voltage differential alarm"),
    8: ("JK_BOX_OT", "warning", "Battery box over-temperature"),
    9: ("JK_BATT_UT", "warning", "Battery low-temperature"),
    10: ("JK_CELL_OV", "fault", "Single cell over-voltage"),
    11: ("JK_CELL_UV", "fault", "Single cell under-voltage"),
    12: ("JK_PROT_309A", "fault", "309_A protection"),
    13: ("JK_PROT_309B", "fault", "309_B protection"),
}


def _decode_jk_temp(raw: int) -> float:
    return float(raw) if raw <= 100 else float(100 - raw)


def parse_jk_rs485_response(raw: bytes) -> BMSTelemetry:
    """Parse a JK BMS RS485 Read-All (0x06) response frame."""
    tel = BMSTelemetry(connected=False, driver="jk_bms", name="JK BMS")
    idx = raw.find(b"\x4E\x57")
    if idx == -1 or len(raw) - idx < 22:
        tel.last_error = "JK BMS frame header (0x4E57) not found or truncated"
        return tel

    frame = raw[idx:]
    frame_len = struct.unpack(">H", frame[2:4])[0]
    total_len = frame_len + 2
    if len(frame) < total_len:
        tel.last_error = f"JK BMS incomplete frame ({len(frame)} < {total_len})"
        return tel

    frame = frame[:total_len]
    # Verify 4-byte checksum at end (big-endian sum of bytes before checksum)
    expected_cs = sum(frame[:-4]) & 0xFFFFFFFF
    actual_cs = struct.unpack(">I", frame[-4:])[0]
    if expected_cs != actual_cs:
        tel.last_error = f"JK BMS checksum mismatch ({actual_cs:#x} != {expected_cs:#x})"
        return tel

    # TLV payload starts at byte 11 and ends before 0x68 + 4-byte checksum
    pos = 11
    end = len(frame) - 5
    temps: List[float] = []
    tel.connected = True

    while pos < end:
        tag = frame[pos]
        pos += 1
        if tag == 0x79:  # Individual cell voltages
            if pos >= end:
                break
            byte_len = frame[pos]
            pos += 1
            cell_end = min(pos + byte_len, end)
            cells: List[float] = []
            while pos + 3 <= cell_end:
                _cell_no = frame[pos]
                mv = struct.unpack(">H", frame[pos + 1 : pos + 3])[0]
                cells.append(round(mv / 1000.0, 4))
                pos += 3
            tel.cell_voltages = cells
        elif tag == 0x80 and pos + 2 <= end:
            tel.mos_temp_c = _decode_jk_temp(struct.unpack(">H", frame[pos : pos + 2])[0])
            pos += 2
        elif tag in (0x81, 0x82) and pos + 2 <= end:
            temps.append(_decode_jk_temp(struct.unpack(">H", frame[pos : pos + 2])[0]))
            pos += 2
        elif tag == 0x83 and pos + 2 <= end:
            tel.pack_voltage = round(struct.unpack(">H", frame[pos : pos + 2])[0] * 0.01, 2)
            pos += 2
        elif tag == 0x84 and pos + 2 <= end:
            raw_i = struct.unpack(">H", frame[pos : pos + 2])[0]
            # Bit 15 = 1 means charging, 0 means discharging (in 0.01A)
            if raw_i & 0x8000:
                tel.pack_current = round((raw_i & 0x7FFF) * 0.01, 2)
            else:
                tel.pack_current = round(-raw_i * 0.01, 2)
            pos += 2
        elif tag == 0x85 and pos + 1 <= end:
            tel.soc = float(frame[pos])
            pos += 1
        elif tag == 0x87 and pos + 2 <= end:
            tel.cycles = struct.unpack(">H", frame[pos : pos + 2])[0]
            pos += 2
        elif tag == 0x89 and pos + 4 <= end:
            tel.capacity_ah = round(struct.unpack(">I", frame[pos : pos + 4])[0] / 1.0, 1)
            pos += 4
        elif tag == 0x8B and pos + 2 <= end:
            warn_bits = struct.unpack(">H", frame[pos : pos + 2])[0]
            for bit, (code, sev, desc) in JK_ALARM_BITS.items():
                if warn_bits & (1 << bit):
                    tel.alarms.append(AlarmItem(code=code, severity=sev, description=desc))
            pos += 2
        elif tag == 0x8C and pos + 2 <= end:
            status_bits = struct.unpack(">H", frame[pos : pos + 2])[0]
            tel.charge_mos_on = bool(status_bits & 0x0001)
            tel.discharge_mos_on = bool(status_bits & 0x0002)
            tel.balancing = bool(status_bits & 0x0004)
            pos += 2
        else:
            # Skip unknown tags safely (most JK tags are 1, 2, or 4 bytes; break to avoid drift)
            break

    tel.temperatures_c = temps
    if tel.capacity_ah > 0:
        tel.remaining_ah = round(tel.capacity_ah * (tel.soc / 100.0), 2)
    return tel


class JKBMSDriver(BMSDriver):
    driver_name = "jk_bms"

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.port = str(cfg.get("port", "/dev/ttyUSB2"))
        self.baudrate = int(cfg.get("baudrate", 115200))
        self._lock = threading.Lock()
        self._ser: Any = None

    def connect(self) -> None:
        with self._lock:
            self._close_unlocked()
            if serial is None:
                return
            try:
                self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=1.0, write_timeout=1.0)
            except Exception as exc:
                logger.warning("Could not open JK BMS on %s: %s", self.port, exc)

    def _close_unlocked(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    def disconnect(self) -> None:
        with self._lock:
            self._close_unlocked()

    def poll(self, fallback_voltage: float = 0.0, fallback_amps: float = 0.0, fallback_soc: float = 0.0) -> BMSTelemetry:
        with self._lock:
            try:
                if self._ser is None or not self._ser.is_open:
                    if serial is None:
                        return BMSTelemetry(connected=False, driver=self.driver_name, name="JK BMS", last_error="pyserial not installed")
                    self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=1.0, write_timeout=1.0)
                self._ser.reset_input_buffer()
                self._ser.write(JK_READ_ALL_CMD)
                self._ser.flush()
                raw = self._ser.read(512)
                return parse_jk_rs485_response(raw)
            except Exception as exc:
                self._close_unlocked()
                return BMSTelemetry(connected=False, driver=self.driver_name, name="JK BMS", last_error=str(exc))
