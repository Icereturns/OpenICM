from __future__ import annotations

import logging
import re
import threading
from typing import Any, Dict, List

from openicm.bms.base import BMSDriver, BMSTelemetry
from openicm.drivers.base import AlarmItem

logger = logging.getLogger("openicm.bms.pylontech")

try:
    import serial
except ImportError:
    serial = None  # type: ignore


def parse_pylontech_pwr(text: str) -> BMSTelemetry:
    """Parse Pylontech RS232 console 'pwr' command output."""
    tel = BMSTelemetry(connected=False, driver="pylontech", name="Pylontech BMS")
    volts: List[float] = []
    amps: List[float] = []
    socs: List[float] = []
    temps: List[float] = []

    for line in text.splitlines():
        # Typical row: 1  52540  1230  25000  23000  24000  3498  3503  Normal  Normal  Normal  92%  ...
        m = re.match(
            r"^\s*(\d+)\s+(\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(\d+)\s+(\d+)\s+\S+\s+\S+\s+\S+\s+(\d+)%",
            line,
        )
        if m:
            volts.append(int(m.group(2)) / 1000.0)
            amps.append(int(m.group(3)) / 1000.0)
            temps.append(int(m.group(4)) / 1000.0)
            socs.append(float(m.group(9)))
            if "Alarm" in line or "Protect" in line:
                tel.alarms.append(AlarmItem(code=f"PYLON_M{m.group(1)}", severity="warning", description=f"Module {m.group(1)} alarm/protection active"))

    if volts:
        tel.connected = True
        tel.pack_voltage = round(sum(volts) / len(volts), 2)
        tel.pack_current = round(sum(amps), 2)
        tel.soc = round(sum(socs) / len(socs), 1)
        tel.temperatures_c = [round(t, 1) for t in temps]
        tel.mos_temp_c = max(tel.temperatures_c) if tel.temperatures_c else 0.0
    else:
        tel.last_error = "No Pylontech module rows parsed from 'pwr'"
    return tel


class PylontechBMSDriver(BMSDriver):
    driver_name = "pylontech"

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
                logger.warning("Could not open Pylontech BMS on %s: %s", self.port, exc)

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
                        return BMSTelemetry(connected=False, driver=self.driver_name, name="Pylontech BMS", last_error="pyserial not installed")
                    self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=1.0, write_timeout=1.0)
                self._ser.reset_input_buffer()
                self._ser.write(b"pwr\n")
                self._ser.flush()
                raw = self._ser.read(2048).decode("ascii", errors="ignore")
                return parse_pylontech_pwr(raw)
            except Exception as exc:
                self._close_unlocked()
                return BMSTelemetry(connected=False, driver=self.driver_name, name="Pylontech BMS", last_error=str(exc))
