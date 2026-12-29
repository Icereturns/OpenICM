from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Tuple

from openicm.bms.base import BMSDriver, BMSTelemetry
from openicm.drivers.base import AlarmItem

logger = logging.getLogger("openicm.bms.victron")

try:
    import serial
except ImportError:
    serial = None  # type: ignore

VICTRON_ALARM_REASONS: Dict[int, Tuple[str, str]] = {
    1: ("VIC_LV", "Low battery voltage"),
    2: ("VIC_HV", "High battery voltage"),
    4: ("VIC_LSOC", "Low SOC"),
    8: ("VIC_LSV", "Low starter voltage"),
    16: ("VIC_HSV", "High starter voltage"),
    32: ("VIC_LT", "Low temperature"),
    64: ("VIC_HT", "High temperature"),
    128: ("VIC_MID", "Mid voltage alarm"),
}


def parse_vedirect_block(text: str) -> BMSTelemetry:
    """Parse a Victron VE.Direct ASCII key-value block (BMV-702 / BMV-712 / SmartShunt)."""
    tel = BMSTelemetry(connected=False, driver="victron_vedirect", name="Victron BMV / SmartShunt")
    fields: Dict[str, str] = {}
    for line in text.splitlines():
        if "\t" in line:
            k, v = line.split("\t", 1)
            fields[k.strip()] = v.strip()

    if "V" not in fields and "SOC" not in fields:
        tel.last_error = "No Victron VE.Direct V/SOC fields found"
        return tel

    tel.connected = True
    if "V" in fields:
        tel.pack_voltage = round(int(fields["V"]) / 1000.0, 2)
    if "I" in fields:
        tel.pack_current = round(int(fields["I"]) / 1000.0, 2)
    if "SOC" in fields:
        tel.soc = round(int(fields["SOC"]) / 10.0, 1)
    if "T" in fields and fields["T"] != "---":
        try:
            t = float(fields["T"])
            tel.temperatures_c = [t]
            tel.mos_temp_c = t
        except ValueError:
            pass
    if "AR" in fields:
        try:
            ar = int(fields["AR"])
            for bit, (code, desc) in VICTRON_ALARM_REASONS.items():
                if ar & bit:
                    tel.alarms.append(AlarmItem(code=code, severity="warning", description=desc))
        except ValueError:
            pass
    return tel


class VictronVEDirectDriver(BMSDriver):
    driver_name = "victron_vedirect"

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.port = str(cfg.get("port", "/dev/ttyUSB2"))
        self.baudrate = int(cfg.get("baudrate", 19200))
        self._lock = threading.Lock()
        self._ser: Any = None

    def connect(self) -> None:
        with self._lock:
            self._close_unlocked()
            if serial is None:
                return
            try:
                self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=1.5)
            except Exception as exc:
                logger.warning("Could not open Victron VE.Direct on %s: %s", self.port, exc)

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
                        return BMSTelemetry(connected=False, driver=self.driver_name, name="Victron BMV", last_error="pyserial not installed")
                    self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=1.5)
                self._ser.reset_input_buffer()
                raw = self._ser.read(512).decode("latin-1", errors="ignore")
                return parse_vedirect_block(raw)
            except Exception as exc:
                self._close_unlocked()
                return BMSTelemetry(connected=False, driver=self.driver_name, name="Victron BMV", last_error=str(exc))
