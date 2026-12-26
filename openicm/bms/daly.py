from __future__ import annotations

import logging
import struct
import threading
from typing import Any, Dict, List, Optional, Tuple

from openicm.bms.base import BMSDriver, BMSTelemetry
from openicm.drivers.base import AlarmItem

logger = logging.getLogger("openicm.bms.daly")

try:
    import serial
except ImportError:
    serial = None  # type: ignore

# Daly 0x98 failure byte/bit definitions (subset of most important protection flags)
DALY_ALARM_BITS: Dict[Tuple[int, int], Tuple[str, str, str]] = {
    (0, 0): ("BMS_OV1", "warning", "Cell over-voltage level 1"),
    (0, 1): ("BMS_OV2", "fault", "Cell over-voltage level 2"),
    (0, 2): ("BMS_UV1", "warning", "Cell under-voltage level 1"),
    (0, 3): ("BMS_UV2", "fault", "Cell under-voltage level 2"),
    (0, 4): ("BMS_POV1", "warning", "Pack over-voltage level 1"),
    (0, 5): ("BMS_POV2", "fault", "Pack over-voltage level 2"),
    (0, 6): ("BMS_PUV1", "warning", "Pack under-voltage level 1"),
    (0, 7): ("BMS_PUV2", "fault", "Pack under-voltage level 2"),
    (1, 0): ("BMS_COT1", "warning", "Charge over-temperature level 1"),
    (1, 1): ("BMS_COT2", "fault", "Charge over-temperature level 2"),
    (1, 2): ("BMS_CUT1", "warning", "Charge under-temperature level 1"),
    (1, 3): ("BMS_CUT2", "fault", "Charge under-temperature level 2"),
    (1, 4): ("BMS_DOT1", "warning", "Discharge over-temperature level 1"),
    (1, 5): ("BMS_DOT2", "fault", "Discharge over-temperature level 2"),
    (1, 6): ("BMS_DUT1", "warning", "Discharge under-temperature level 1"),
    (1, 7): ("BMS_DUT2", "fault", "Discharge under-temperature level 2"),
    (2, 0): ("BMS_COC1", "warning", "Charge over-current level 1"),
    (2, 1): ("BMS_COC2", "fault", "Charge over-current level 2"),
    (2, 2): ("BMS_DOC1", "warning", "Discharge over-current level 1"),
    (2, 3): ("BMS_DOC2", "fault", "Discharge over-current level 2"),
    (2, 4): ("BMS_SOC_H", "warning", "SOC too high"),
    (2, 6): ("BMS_SOC_L", "warning", "SOC too low"),
    (3, 0): ("BMS_DIFF_V", "warning", "Excessive cell voltage differential"),
    (3, 2): ("BMS_DIFF_T", "warning", "Excessive temperature differential"),
    (4, 0): ("BMS_CMOS_OT", "fault", "Charge MOSFET over-temperature"),
    (4, 1): ("BMS_DMOS_OT", "fault", "Discharge MOSFET over-temperature"),
    (6, 0): ("BMS_SC", "fault", "Short circuit protection triggered"),
}


def build_daly_request(cmd_id: int, host_addr: int = 0x40) -> bytes:
    """Build a 13-byte Daly BMS UART/RS485 request frame."""
    frame = bytes([0xA5, host_addr, cmd_id & 0xFF, 0x08, 0, 0, 0, 0, 0, 0, 0, 0])
    checksum = sum(frame) & 0xFF
    return frame + bytes([checksum])


def validate_daly_frame(raw: bytes) -> Optional[Tuple[int, bytes]]:
    """Validate a 13-byte Daly response frame and return (cmd_id, 8-byte data)."""
    if len(raw) < 13 or raw[0] != 0xA5:
        return None
    frame = raw[:13]
    if (sum(frame[:12]) & 0xFF) != frame[12]:
        return None
    return frame[2], frame[4:12]


def parse_daly_90(data: bytes) -> Dict[str, float]:
    """Parse Daly 0x90: pack voltage, current, SOC."""
    v_raw, _acq, i_raw, soc_raw = struct.unpack(">HHHH", data)
    return {
        "pack_voltage": round(v_raw / 10.0, 2),
        "pack_current": round((i_raw - 30000) / 10.0, 2),
        "soc": round(soc_raw / 10.0, 1),
    }


def parse_daly_93(data: bytes) -> Dict[str, Any]:
    """Parse Daly 0x93: MOS status and remaining capacity (mAh)."""
    chg_mos = bool(data[1])
    dis_mos = bool(data[2])
    rem_mah = struct.unpack(">I", data[4:8])[0]
    return {
        "charge_mos_on": chg_mos,
        "discharge_mos_on": dis_mos,
        "remaining_ah": round(rem_mah / 1000.0, 2),
    }


def parse_daly_95_frames(frames: List[bytes], cell_count: int = 16) -> List[float]:
    """Parse one or more Daly 0x95 cell voltage frames (3 cells per frame, mV)."""
    cells: Dict[int, float] = {}
    for data in frames:
        if len(data) < 7:
            continue
        frame_no = data[0]
        if frame_no < 1 or frame_no > 16:
            continue
        for i in range(3):
            cell_idx = (frame_no - 1) * 3 + i
            if cell_idx >= cell_count:
                break
            mv = struct.unpack(">H", data[1 + i * 2 : 3 + i * 2])[0]
            if 500 <= mv <= 5000:
                cells[cell_idx] = round(mv / 1000.0, 4)
    return [cells[k] for k in sorted(cells.keys())]


def parse_daly_98_alarms(data: bytes) -> List[AlarmItem]:
    """Parse Daly 0x98 8-byte failure status into AlarmItems."""
    alarms: List[AlarmItem] = []
    for (byte_idx, bit_idx), (code, sev, desc) in DALY_ALARM_BITS.items():
        if byte_idx < len(data) and (data[byte_idx] & (1 << bit_idx)):
            alarms.append(AlarmItem(code=code, severity=sev, description=desc))
    return alarms


class DalyBMSDriver(BMSDriver):
    driver_name = "daly"

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.port = str(cfg.get("port", "/dev/ttyUSB2"))
        self.baudrate = int(cfg.get("baudrate", 9600))
        self.cell_count = int(cfg.get("cell_count", 16))
        self.capacity_ah = float(cfg.get("capacity_ah", 280.0))
        self._lock = threading.Lock()
        self._ser: Any = None

    def connect(self) -> None:
        with self._lock:
            self._close_unlocked()
            if serial is None:
                return
            try:
                self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=0.8, write_timeout=0.8)
            except Exception as exc:
                logger.warning("Could not open Daly BMS on %s: %s", self.port, exc)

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

    def _query(self, cmd_id: int, expected_frames: int = 1) -> List[bytes]:
        if self._ser is None or not self._ser.is_open:
            if serial is None:
                return []
            self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=0.8, write_timeout=0.8)
        self._ser.reset_input_buffer()
        self._ser.write(build_daly_request(cmd_id))
        self._ser.flush()
        raw = self._ser.read(13 * expected_frames)
        results: List[bytes] = []
        for off in range(0, len(raw), 13):
            parsed = validate_daly_frame(raw[off : off + 13])
            if parsed and parsed[0] == cmd_id:
                results.append(parsed[1])
        return results

    def poll(self, fallback_voltage: float = 0.0, fallback_amps: float = 0.0, fallback_soc: float = 0.0) -> BMSTelemetry:
        tel = BMSTelemetry(connected=False, driver=self.driver_name, name="Daly BMS", capacity_ah=self.capacity_ah)
        with self._lock:
            try:
                r90 = self._query(0x90, 1)
                if not r90:
                    tel.last_error = "No response from Daly BMS (0x90)"
                    return tel
                tel.connected = True
                p90 = parse_daly_90(r90[0])
                tel.pack_voltage = p90["pack_voltage"]
                tel.pack_current = p90["pack_current"]
                tel.soc = p90["soc"]

                r92 = self._query(0x92, 1)
                if r92:
                    t_max = r92[0][0] - 40
                    t_min = r92[0][2] - 40
                    tel.temperatures_c = [float(t_max), float(t_min)]
                    tel.mos_temp_c = float(t_max)

                r93 = self._query(0x93, 1)
                if r93:
                    p93 = parse_daly_93(r93[0])
                    tel.charge_mos_on = p93["charge_mos_on"]
                    tel.discharge_mos_on = p93["discharge_mos_on"]
                    tel.remaining_ah = p93["remaining_ah"]

                r94 = self._query(0x94, 1)
                if r94:
                    detected_cells = r94[0][0]
                    if 4 <= detected_cells <= 32:
                        self.cell_count = detected_cells
                    tel.cycles = struct.unpack(">H", r94[0][5:7])[0]

                n_frames = (self.cell_count + 2) // 3
                r95 = self._query(0x95, n_frames)
                if r95:
                    tel.cell_voltages = parse_daly_95_frames(r95, self.cell_count)

                r98 = self._query(0x98, 1)
                if r98:
                    tel.alarms = parse_daly_98_alarms(r98[0])

                return tel
            except Exception as exc:
                self._close_unlocked()
                tel.last_error = str(exc)
                return tel
