from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List

from openicm.bms.base import BMSDriver, BMSTelemetry

logger = logging.getLogger("openicm.bms.seplos")

try:
    import serial
except ImportError:
    serial = None  # type: ignore


def _seplos_chksum(payload: str) -> str:
    s = sum(ord(c) for c in payload)
    cs = ((~s) + 1) & 0xFFFF
    return f"{cs:04X}"


def build_seplos_telemetry_cmd(addr: int = 0) -> bytes:
    """Build standard Seplos/Pace/Narada RS485 telemetry request (CID2=0x42)."""
    body = f"20{addr:02X}4642E002{addr:02X}"
    return f"~{body}{_seplos_chksum(body)}\r".encode("ascii")


def parse_seplos_telemetry(raw: bytes) -> BMSTelemetry:
    """Parse Seplos/Pace/Narada ASCII RS485 telemetry frame (~20...\\r)."""
    tel = BMSTelemetry(connected=False, driver="seplos_pace", name="Seplos / Pace / Narada BMS")
    text = raw.decode("ascii", errors="ignore").strip()
    start = text.find("~")
    if start == -1 or len(text) - start < 40:
        tel.last_error = "Seplos/Pace frame missing '~' or truncated"
        return tel

    frame = text[start + 1 :]
    if len(frame) < 20:
        tel.last_error = "Seplos/Pace frame too short"
        return tel

    body, recv_cs = frame[:-4], frame[-4:]
    if _seplos_chksum(body) != recv_cs.upper():
        tel.last_error = "Seplos/Pace checksum mismatch"
        return tel

    # INFO hex payload begins at index 12 (after VER, ADR, CID1, RTN, LENGTH)
    info = body[12:]
    if len(info) < 20:
        tel.last_error = "Seplos/Pace INFO section too short"
        return tel

    try:
        # Skip infoflag (2 hex) + pack addr (2 hex)
        pos = 4
        cell_count = int(info[pos : pos + 2], 16)
        pos += 2
        cells: List[float] = []
        for _ in range(cell_count):
            mv = int(info[pos : pos + 4], 16)
            cells.append(round(mv / 1000.0, 4))
            pos += 4
        tel.cell_voltages = cells

        temp_count = int(info[pos : pos + 2], 16)
        pos += 2
        temps: List[float] = []
        for _ in range(temp_count):
            raw_t = int(info[pos : pos + 4], 16)
            temps.append(round((raw_t - 2731) / 10.0, 1))
            pos += 4
        tel.temperatures_c = temps
        if temps:
            tel.mos_temp_c = temps[-1]

        # Signed 16-bit pack current (0.01A)
        cur_raw = int(info[pos : pos + 4], 16)
        if cur_raw >= 0x8000:
            cur_raw -= 0x10000
        tel.pack_current = round(cur_raw / 100.0, 2)
        pos += 4

        # Pack voltage (0.01V)
        tel.pack_voltage = round(int(info[pos : pos + 4], 16) / 100.0, 2)
        pos += 4

        # Remaining capacity (0.01Ah)
        tel.remaining_ah = round(int(info[pos : pos + 4], 16) / 100.0, 2)
        pos += 4

        # Skip custom byte (2 hex)
        pos += 2
        if pos + 4 <= len(info):
            tel.capacity_ah = round(int(info[pos : pos + 4], 16) / 100.0, 2)
            pos += 4
        if pos + 4 <= len(info):
            tel.soc = round(int(info[pos : pos + 4], 16) / 10.0, 1)
            pos += 4
        elif tel.capacity_ah > 0:
            tel.soc = round((tel.remaining_ah / tel.capacity_ah) * 100.0, 1)

        if pos + 4 <= len(info):
            tel.cycles = int(info[pos : pos + 4], 16)

        tel.connected = True
    except Exception as exc:
        tel.last_error = f"Seplos/Pace parse error: {exc}"
    return tel


class SeplosPaceBMSDriver(BMSDriver):
    driver_name = "seplos_pace"

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.port = str(cfg.get("port", "/dev/ttyUSB2"))
        self.baudrate = int(cfg.get("baudrate", 19200))
        self.address = int(cfg.get("address", 0))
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
                logger.warning("Could not open Seplos/Pace BMS on %s: %s", self.port, exc)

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
                        return BMSTelemetry(connected=False, driver=self.driver_name, name="Seplos / Pace BMS", last_error="pyserial not installed")
                    self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=1.0, write_timeout=1.0)
                self._ser.reset_input_buffer()
                self._ser.write(build_seplos_telemetry_cmd(self.address))
                self._ser.flush()
                raw = self._ser.read_until(b"\r")
                return parse_seplos_telemetry(raw)
            except Exception as exc:
                self._close_unlocked()
                return BMSTelemetry(connected=False, driver=self.driver_name, name="Seplos / Pace BMS", last_error=str(exc))
