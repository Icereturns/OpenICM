from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from openicm.drivers.base import AlarmItem, InverterDriver, InverterTelemetry, SystemTelemetry
from openicm.drivers.models import get_model_spec, guess_model_from_probe
from openicm.drivers.usb_manager import (
    list_candidate_ports,
    match_inverters_by_serial,
    reset_usb_device_by_port,
)

logger = logging.getLogger("openicm.pi30")


def is_valid_voltronic_serial(value: Optional[str]) -> bool:
    """
    Validate a Voltronic QID serial number (typically 14-16 decimal digits).
    Rejects NAK, garbage, and QPIWS 32/36-bit binary alarm strings like '10000000000000000000000000000000'.
    """
    if not value:
        return False
    s = value.strip()
    if len(s) < 8 or len(s) > 20 or not s.isdigit():
        return False
    if set(s).issubset({"0", "1"}):
        return False
    return True

try:
    import serial
except ImportError:
    serial = None  # type: ignore

# Standard Voltronic PI30 QPIWS bit positions (0-indexed from left of binary string)
# Tuple: (code, severity, description)
QPIWS_BITS: List[Optional[Tuple[str, str, str]]] = [
    None,  # 0: Reserved
    ("W01", "fault", "Inverter fault"),
    ("W02", "fault", "Bus over voltage"),
    ("W03", "fault", "Bus under voltage"),
    ("W04", "fault", "Bus soft start fail"),
    ("W05", "warning", "Line fail / Utility power failure"),
    ("W06", "warning", "OPV short"),
    ("W07", "fault", "Inverter voltage too low"),
    ("W08", "fault", "Inverter voltage too high"),
    ("W09", "warning", "Over temperature"),
    ("W10", "warning", "Fan locked"),
    ("W11", "warning", "Battery voltage high"),
    ("W12", "warning", "Battery low alarm"),
    None,  # 13: Reserved
    ("W14", "warning", "Battery under shutdown"),
    None,  # 15: Reserved
    ("W16", "warning", "Overload"),
    ("W17", "warning", "EEPROM fault"),
    ("W18", "fault", "Inverter over current"),
    ("W19", "fault", "Inverter soft fail"),
    ("W20", "fault", "Self test fail"),
    ("W21", "fault", "OP DC voltage over"),
    ("W22", "fault", "Battery connection open"),
    ("W23", "fault", "Current sensor fail"),
    ("W24", "fault", "Battery short"),
    ("W25", "warning", "Power limit"),
    ("W26", "warning", "PV voltage high 1"),
    ("W27", "fault", "MPPT overload fault 1"),
    ("W28", "warning", "MPPT overload warning 1"),
    ("W29", "warning", "Battery too low to charge 1"),
    ("W30", "warning", "PV voltage high 2"),
    ("W31", "fault", "MPPT overload fault 2"),
    ("W32", "warning", "MPPT overload warning 2"),
    ("W33", "warning", "Battery too low to charge 2"),
    ("W34", "warning", "DC/DC over current"),
    ("W35", "warning", "Battery equalization active"),
]

QMOD_MAP = {
    "P": "Power On",
    "S": "Standby",
    "L": "Line (Grid)",
    "B": "Battery",
    "F": "Fault",
    "H": "Power Saving",
    "Y": "Bypass",
}

OUTPUT_PRIORITY_TO_PI30 = {
    "GRID": "POP00",
    "UTILITY": "POP00",
    "SOLAR": "POP01",
    "SOLAR_FIRST": "POP01",
    "SBU": "POP02",
    "SUB": "POP01",  # On Axpert MAX/King, POP01 is SUB (Solar-Utility-Battery)
}

CHARGER_PRIORITY_TO_PI30 = {
    "UTILITY_FIRST": "PCP00",
    "SOLAR_FIRST": "PCP01",
    "UTILITY_AND_SOLAR": "PCP02",
    "SOLAR_AND_UTILITY": "PCP02",
    "SOLAR_ONLY": "PCP03",
}


def crc16_xmodem(data: bytes) -> bytes:
    """Compute Voltronic PI30 CRC-16/XMODEM with reserved-byte adjustment."""
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    hi = (crc >> 8) & 0xFF
    lo = crc & 0xFF
    # Voltronic protocol avoids 0x0A (\n), 0x0D (\r), and 0x28 ('(') in CRC bytes
    if hi in (0x0A, 0x0D, 0x28):
        hi = (hi + 1) & 0xFF
    if lo in (0x0A, 0x0D, 0x28):
        lo = (lo + 1) & 0xFF
    return bytes([hi, lo])


def build_command(cmd: str) -> bytes:
    raw = cmd.encode("ascii")
    return raw + crc16_xmodem(raw) + b"\r"


def parse_response(raw: bytes) -> Tuple[bool, str]:
    """Validate framing and CRC-16 of a Voltronic PI30 response."""
    if not raw or len(raw) < 4:
        return False, "Empty or truncated frame"
    cr_idx = raw.find(b"\r")
    if cr_idx != -1:
        frame = raw[:cr_idx]
    else:
        frame = raw
    if len(frame) < 3 or frame[0:1] != b"(":
        return False, "Missing leading '('"
    payload_bytes = frame[:-2]
    received_crc = frame[-2:]
    expected_crc = crc16_xmodem(payload_bytes)
    if received_crc != expected_crc:
        return False, f"CRC mismatch (got {received_crc.hex()}, expected {expected_crc.hex()})"
    try:
        payload = payload_bytes[1:].decode("ascii")
    except UnicodeDecodeError:
        return False, "Non-ASCII bytes in payload"
    return True, payload


def parse_qpigs(payload: str) -> Dict[str, Any]:
    """Parse QPIGS response payload (without leading '(')."""
    parts = payload.strip().split()
    if len(parts) < 17:
        raise ValueError(f"QPIGS expected >=17 fields, got {len(parts)}: {payload!r}")
    data: Dict[str, Any] = {
        "grid_voltage": float(parts[0]),
        "grid_frequency": float(parts[1]),
        "ac_output_voltage": float(parts[2]),
        "ac_output_frequency": float(parts[3]),
        "ac_output_apparent_va": float(parts[4]),
        "ac_output_active_w": float(parts[5]),
        "load_percent": float(parts[6]),
        "bus_voltage": float(parts[7]),
        "battery_voltage": float(parts[8]),
        "battery_charge_amps": float(parts[9]),
        "battery_soc": float(parts[10]),
        "heatsink_temp_c": float(parts[11]),
        "pv1_current": float(parts[12]),
        "pv1_voltage": float(parts[13]),
        "scc_battery_voltage": float(parts[14]),
        "battery_discharge_amps": float(parts[15]),
        "device_status": parts[16],
    }
    if len(parts) >= 20:
        try:
            data["pv1_watts"] = float(parts[19])
        except ValueError:
            data["pv1_watts"] = round(data["pv1_voltage"] * data["pv1_current"], 1)
    else:
        data["pv1_watts"] = round(data["pv1_voltage"] * data["pv1_current"], 1)
    return data


def parse_qpigs2(payload: str) -> Dict[str, float]:
    """Parse QPIGS2 response payload for dual-MPPT Axpert MAX units."""
    parts = payload.strip().split()
    if len(parts) < 3:
        raise ValueError(f"QPIGS2 expected >=3 fields, got {len(parts)}")
    pv2_current = float(parts[0])
    pv2_voltage = float(parts[1])
    pv2_watts = float(parts[2])
    return {
        "pv2_current": pv2_current,
        "pv2_voltage": pv2_voltage,
        "pv2_watts": pv2_watts,
    }


def parse_qpgs(payload: str) -> Dict[str, Any]:
    """Parse QPGSn parallel inverter status response."""
    parts = payload.strip().split()
    if len(parts) < 20:
        raise ValueError(f"QPGS expected >=20 fields, got {len(parts)}")
    # Parallel output mode code in field 20 (0=Single, 1=Parallel, 2=Phase1, 3=Phase2, 4=Phase3)
    out_mode_map = {"0": "Single", "1": "Parallel", "2": "3P-Phase 1", "3": "3P-Phase 2", "4": "3P-Phase 3"}
    pv1_v = float(parts[14])
    pv1_i = float(parts[25]) if len(parts) > 25 else 0.0
    batt_dis_a = float(parts[26]) if len(parts) > 26 else 0.0
    pv2_v = float(parts[27]) if len(parts) > 27 else 0.0
    pv2_i = float(parts[28]) if len(parts) > 28 else 0.0
    return {
        "parallel_exists": parts[0] == "1",
        "serial_number": parts[1],
        "work_mode_code": parts[2],
        "fault_code": parts[3],
        "grid_voltage": float(parts[4]),
        "grid_frequency": float(parts[5]),
        "ac_output_voltage": float(parts[6]),
        "ac_output_frequency": float(parts[7]),
        "ac_output_apparent_va": float(parts[8]),
        "ac_output_active_w": float(parts[9]),
        "load_percent": float(parts[10]),
        "battery_voltage": float(parts[11]),
        "battery_charge_amps": float(parts[12]),
        "battery_discharge_amps": batt_dis_a,
        "battery_soc": float(parts[13]),
        "pv1_voltage": pv1_v,
        "pv1_current": pv1_i,
        "pv1_watts": round(pv1_v * pv1_i, 1),
        "pv2_voltage": pv2_v,
        "pv2_current": pv2_i,
        "pv2_watts": round(pv2_v * pv2_i, 1),
        "total_charge_amps": float(parts[15]),
        "total_apparent_va": float(parts[16]),
        "total_active_w": float(parts[17]),
        "total_load_percent": float(parts[18]),
        "parallel_role": out_mode_map.get(parts[20] if len(parts) > 20 else "1", "Parallel"),
    }


def parse_qpiws(payload: str) -> List[AlarmItem]:
    """Decode QPIWS binary warning/fault bitstring into AlarmItem list."""
    bits = payload.strip()
    alarms: List[AlarmItem] = []
    for idx, ch in enumerate(bits):
        if ch == "1" and idx < len(QPIWS_BITS):
            meta = QPIWS_BITS[idx]
            if meta is not None:
                code, severity, desc = meta
                alarms.append(AlarmItem(code=code, severity=severity, description=desc))
    return alarms


def parse_qmod(payload: str) -> Tuple[str, str]:
    code = payload.strip()[:1]
    return code, QMOD_MAP.get(code, f"Unknown ({code})")


def parse_charge_amp_list(payload: str) -> List[int]:
    """Parse QMCHGCR / QMUCHGCR space-separated supported charge current steps."""
    vals: List[int] = []
    for tok in payload.strip().split():
        if tok.isdigit():
            n = int(tok)
            if 2 <= n <= 250 and n not in vals:
                vals.append(n)
    return sorted(vals)


def parse_qflag(payload: str) -> Dict[str, bool]:
    """Parse QFLAG response like 'EakuvxDjbxyz' into enabled/disabled flags."""
    s = payload.strip()
    enabled: Dict[str, bool] = {}
    mode: Optional[bool] = None
    for ch in s:
        if ch == "E":
            mode = True
        elif ch == "D":
            mode = False
        elif mode is not None and ch.isalpha():
            enabled[ch.lower()] = mode
    return enabled


def parse_qpiri(payload: str) -> Dict[str, Any]:
    """Parse QPIRI device rating & current settings."""
    parts = payload.strip().split()
    if len(parts) < 18:
        return {}
    out_prio_map = {"0": "GRID", "1": "SOLAR", "2": "SBU"}
    chg_prio_map = {"0": "UTILITY_FIRST", "1": "SOLAR_FIRST", "2": "UTILITY_AND_SOLAR", "3": "SOLAR_ONLY"}
    res: Dict[str, Any] = {
        "back_to_grid_voltage": float(parts[8]),
        "bulk_voltage": float(parts[10]),
        "float_voltage": float(parts[11]),
        "max_ac_charge_amps": int(float(parts[13])),
        "max_total_charge_amps": int(float(parts[14])),
        "output_priority": out_prio_map.get(parts[16], "SBU"),
        "charger_priority": chg_prio_map.get(parts[17], "SOLAR_ONLY"),
    }
    if len(parts) >= 23:
        try:
            res["back_to_discharge_voltage"] = float(parts[22])
        except ValueError:
            pass
    return res


class _PI30PortConnection:
    """Thread-safe serial or Linux hidraw transport for one Voltronic inverter."""

    def __init__(self, inv_cfg: Dict[str, Any]):
        self.inv_id: int = int(inv_cfg.get("id", 1))
        self.name: str = str(inv_cfg.get("name", f"Inverter {self.inv_id}"))
        self.port: str = str(inv_cfg.get("port", "/dev/ttyUSB0"))
        self.baudrate: int = int(inv_cfg.get("baudrate", 2400))
        self.transport: str = str(inv_cfg.get("transport", "serial"))
        self.model_key: str = str(inv_cfg.get("model_key") or "mks2_11000")
        spec = get_model_spec(self.model_key)
        self.rated_ac_w: int = int(inv_cfg.get("rated_ac_w") or spec["rated_ac_w"])
        self.max_pv_w: int = int(inv_cfg.get("max_pv_w") or spec["max_pv_w"])
        self.role: str = str(inv_cfg.get("role") or "main").lower()
        self.group_name: str = str(inv_cfg.get("group_name") or ("Chargers" if self.role == "charger_only" else "Main Bank"))
        self.pinned_serial: str = str(inv_cfg.get("serial_number") or "").strip()
        self._lock = threading.Lock()
        self._ser: Any = None
        self._hid_fd: Optional[int] = None
        self.consecutive_failures: int = 0
        self.last_recovery_ts: float = 0.0
        # Auto-reject corrupted binary bitstrings (e.g. QPIWS 100000...000) that could have been saved previously
        if self.pinned_serial and not is_valid_voltronic_serial(self.pinned_serial):
            logger.warning("Ignoring invalid pinned serial '%s' on %s", self.pinned_serial, self.name)
            self.pinned_serial = ""
        self.serial_number: str = self.pinned_serial
        self.firmware_main: str = ""
        self.firmware_panel: str = ""
        self.initialized_info: bool = False

    def open(self) -> None:
        with self._lock:
            self._close_unlocked()
            if self.transport == "parallel_bus":
                return
            if self.transport == "hidraw":
                self._hid_fd = os.open(self.port, os.O_RDWR | os.O_NONBLOCK)
            else:
                if serial is None:
                    raise RuntimeError("pyserial is not installed")
                self._ser = serial.Serial(
                    port=self.port,
                    baudrate=self.baudrate,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    timeout=1.5,
                    write_timeout=1.5,
                )

    def _close_unlocked(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None
        if self._hid_fd is not None:
            try:
                os.close(self._hid_fd)
            except Exception:
                pass
            self._hid_fd = None

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def query(self, cmd: str, timeout: float = 2.0) -> Tuple[bool, str]:
        frame = build_command(cmd)
        with self._lock:
            try:
                if self.transport == "hidraw":
                    if self._hid_fd is None:
                        self._hid_fd = os.open(self.port, os.O_RDWR | os.O_NONBLOCK)
                    # HID reports are sent in 8-byte chunks
                    for i in range(0, len(frame), 8):
                        chunk = frame[i : i + 8].ljust(8, b"\x00")
                        os.write(self._hid_fd, chunk)
                    buf = bytearray()
                    deadline = time.monotonic() + timeout
                    while time.monotonic() < deadline:
                        try:
                            chunk = os.read(self._hid_fd, 8)
                            if chunk:
                                buf.extend(chunk)
                                if b"\r" in buf:
                                    break
                        except BlockingIOError:
                            time.sleep(0.02)
                    raw = bytes(buf)
                else:
                    if self._ser is None or not self._ser.is_open:
                        if serial is None:
                            return False, "pyserial not installed"
                        self._ser = serial.Serial(
                            port=self.port,
                            baudrate=self.baudrate,
                            timeout=timeout,
                            write_timeout=timeout,
                        )
                    self._ser.reset_input_buffer()
                    self._ser.write(frame)
                    self._ser.flush()
                    raw = self._ser.read_until(b"\r")
                ok, payload = parse_response(raw)
                if ok:
                    self.consecutive_failures = 0
                else:
                    self.consecutive_failures += 1
                return ok, payload
            except Exception as exc:
                self.consecutive_failures += 1
                self._close_unlocked()
                return False, str(exc)


class VoltronicPI30Driver(InverterDriver):
    driver_name = "voltronic_pi30"

    def __init__(self, hardware_cfg: Dict[str, Any]):
        self.hardware_cfg = hardware_cfg
        self.conns: List[_PI30PortConnection] = [
            _PI30PortConnection(cfg) for cfg in hardware_cfg.get("inverters", [])
        ]
        self._last_qpiri: Dict[int, Dict[str, Any]] = {}
        self._last_qflag: Dict[int, Dict[str, bool]] = {}
        self._parallel_master_sn: Dict[int, str] = {}
        self._ac_amp_steps: Dict[int, List[int]] = {}
        self._tot_amp_steps: Dict[int, List[int]] = {}
        self._poll_counter = 0

    def connect(self) -> None:
        # If any inverter has a pinned serial number, scan & bind ports by QID serial first!
        if any(c.pinned_serial for c in self.conns):
            self._rebind_by_serial()
        for conn in self.conns:
            try:
                conn.open()
            except Exception as exc:
                logger.warning("Could not open %s (%s): %s", conn.name, conn.port, exc)

    def _probe_port_info(self, port: str, transport: str, baudrate: int = 2400) -> Optional[Dict[str, Any]]:
        """Temporarily open a candidate port and query QID + QPI + QMN + QPIRI + QPIGS2 + QPGS0..8."""
        probe = _PI30PortConnection({"id": 0, "name": "probe", "port": port, "baudrate": baudrate, "transport": transport})
        try:
            probe.open()
            ok, payload = probe.query("QID", timeout=1.0)
            if not ok or not is_valid_voltronic_serial(payload):
                # 1-retry wake-up for USB-to-RS232 adapters waking from sleep
                time.sleep(0.25)
                ok, payload = probe.query("QID", timeout=1.0)
            if not ok or not is_valid_voltronic_serial(payload):
                return None
            sn = payload.strip()
            ok_qpi, qpi = probe.query("QPI", timeout=0.8)
            qpi_s = qpi.strip() if (ok_qpi and qpi.strip() != "NAK") else ""
            ok_qmn, qmn = probe.query("QMN", timeout=0.8)
            qmn_s = qmn.strip() if (ok_qmn and qmn.strip() != "NAK") else ""
            rated_ac_w = 0.0
            batt_v = 48.0
            ok_r, p_r = probe.query("QPIRI", timeout=0.8)
            if ok_r and p_r.strip() != "NAK":
                parts = p_r.strip().split()
                try:
                    if len(parts) > 5:
                        rated_ac_w = float(parts[5])
                    if len(parts) > 7:
                        batt_v = float(parts[7])
                except ValueError:
                    pass
            ok_p2, p2 = probe.query("QPIGS2", timeout=0.6)
            has_pv2 = bool(ok_p2 and p2.strip() and p2.strip() != "NAK")
            # Discover any parallel bus siblings via QPGS0..QPGS8 (enables 1-USB Pi Zero parallel stacks)
            parallel_siblings: List[str] = []
            for slot in range(9):
                ok_pg, p_pg = probe.query(f"QPGS{slot}", timeout=0.6)
                if not ok_pg or not p_pg or p_pg.strip() == "NAK":
                    if slot >= 2 and not parallel_siblings:
                        break
                    continue
                try:
                    pg = parse_qpgs(p_pg)
                except Exception:
                    continue
                if pg.get("parallel_exists"):
                    p_sn = str(pg.get("serial_number") or "").strip()
                    if is_valid_voltronic_serial(p_sn) and p_sn != sn and p_sn not in parallel_siblings:
                        parallel_siblings.append(p_sn)
            guessed = guess_model_from_probe(
                qpi=qpi_s,
                qmn=qmn_s,
                rated_ac_w=rated_ac_w,
                battery_nominal_v=batt_v,
                has_pv2=has_pv2,
            )
            return {
                "serial_number": sn,
                "port": port,
                "transport": transport,
                "qpi": qpi_s,
                "qmn": qmn_s,
                "rated_ac_w": rated_ac_w,
                "battery_nominal_v": batt_v,
                "has_pv2": has_pv2,
                "guessed_model": guessed,
                "parallel_siblings": parallel_siblings,
            }
        except Exception:
            pass
        finally:
            probe.close()
        return None

    def discover_inverters(self) -> List[Dict[str, Any]]:
        """Scan all candidate serial/HID ports and return discovered Voltronic inverters (+ parallel bus siblings)."""
        for c in self.conns:
            c.close()

        found: List[Dict[str, Any]] = []
        seen_serials = set()
        sibling_candidates: List[Tuple[str, Dict[str, Any]]] = []
        for port, transport in list_candidate_ports():
            info = self._probe_port_info(port, transport)
            if info and info["serial_number"] not in seen_serials:
                seen_serials.add(info["serial_number"])
                for p_sn in info.pop("parallel_siblings", []):
                    sibling_candidates.append((p_sn, info))
                found.append(info)
        # Only add parallel siblings via parallel_bus when opt-in single_usb_parallel mode is enabled
        if bool(self.hardware_cfg.get("single_usb_parallel", False)):
            for p_sn, parent_info in sibling_candidates:
                if p_sn not in seen_serials:
                    seen_serials.add(p_sn)
                    found.append({
                        "serial_number": p_sn,
                        "port": "parallel_bus",
                        "transport": "parallel_bus",
                        "qpi": parent_info.get("qpi", ""),
                        "qmn": parent_info.get("qmn", ""),
                        "rated_ac_w": parent_info.get("rated_ac_w", 0.0),
                        "battery_nominal_v": parent_info.get("battery_nominal_v", 48.0),
                        "has_pv2": parent_info.get("has_pv2", False),
                        "guessed_model": parent_info.get("guessed_model", ""),
                        "via_parallel_bus": True,
                    })
        return found

    def _rebind_by_serial(self) -> Dict[int, Tuple[str, str]]:
        """Scan direct USB ports and re-assign USB-configured inverters by pinned serial number."""
        found = self.discover_inverters()
        # Never demote a USB-configured inverter to parallel_bus during startup/reload rebind
        discovered_map = {
            item["serial_number"]: (item["port"], item["transport"])
            for item in found
            if item.get("transport") != "parallel_bus"
        }
        inv_cfgs = [c for c in self.hardware_cfg.get("inverters", []) if c.get("transport") != "parallel_bus"]
        assignments = match_inverters_by_serial(inv_cfgs, discovered_map)
        for conn in self.conns:
            if conn.transport == "parallel_bus":
                continue
            if conn.inv_id in assignments:
                new_port, new_transport = assignments[conn.inv_id]
                if new_port != conn.port or new_transport != conn.transport:
                    logger.info(
                        "Serial-bound %s (SN %s): %s -> %s (%s)",
                        conn.name,
                        conn.pinned_serial or "unpinned",
                        conn.port,
                        new_port,
                        new_transport,
                    )
                    conn.close()
                    conn.port = new_port
                    conn.transport = new_transport
        return assignments

    def recover_inverter(self, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        """
        Reset stuck USB port(s) via Linux USBDEVFS_RESET and re-bind offline inverter(s) by serial number
        WITHOUT closing or disturbing currently healthy inverters.
        """
        targets = [c for c in self.conns if inverter_id is None or c.inv_id == inverter_id]
        if not targets:
            return False, f"Inverter {inverter_id} not found"

        target_ids = {c.inv_id for c in targets}
        healthy_ports = {
            (c.port or "").strip()
            for c in self.conns
            if c.inv_id not in target_ids and c.consecutive_failures == 0 and c.initialized_info and c.port
        }

        notes: List[str] = []
        for conn in targets:
            conn.close()
            ok, msg = reset_usb_device_by_port(conn.port)
            notes.append(f"Inv{conn.inv_id}: {msg}")
            conn.last_recovery_ts = time.monotonic()

        # Probe only unclaimed OS ports so healthy inverters are never closed or interrupted
        discovered_map: Dict[str, Tuple[str, str]] = {}
        for port, transport in list_candidate_ports():
            if port in healthy_ports:
                continue
            info = self._probe_port_info(port, transport)
            if info and info["serial_number"] not in discovered_map:
                discovered_map[info["serial_number"]] = (info["port"], info["transport"])

        rebound = 0
        for conn in targets:
            sn = (conn.pinned_serial or conn.serial_number or "").strip()
            if sn and sn in discovered_map:
                new_port, new_transport = discovered_map[sn]
                if new_port != conn.port or new_transport != conn.transport:
                    logger.info("Serial-rebound %s (SN %s): %s -> %s", conn.name, sn, conn.port, new_port)
                    conn.port = new_port
                    conn.transport = new_transport
                rebound += 1
            try:
                conn.open()
                conn.consecutive_failures = 0
            except Exception as exc:
                notes.append(f"Inv{conn.inv_id} reopen: {exc}")

        return True, f"Rebound {rebound} inverter(s). " + "; ".join(notes)

    def disconnect(self) -> None:
        for conn in self.conns:
            conn.close()

    def _poll_one(self, conn: _PI30PortConnection) -> InverterTelemetry:
        tel = InverterTelemetry(
            inverter_id=conn.inv_id,
            name=conn.name,
            connected=False,
            active_port=conn.port,
            pinned_serial=conn.pinned_serial,
            rated_ac_w=conn.rated_ac_w,
            max_pv_w=conn.max_pv_w,
            role=conn.role,
            group_name=conn.group_name,
        )

        # USB Watchdog: if failures exceed threshold, trigger targeted USB reset + serial re-discovery
        watchdog_on = bool(self.hardware_cfg.get("usb_watchdog_enabled", True))
        max_fail = max(5, int(self.hardware_cfg.get("usb_watchdog_max_failures", 20)))
        if watchdog_on and conn.consecutive_failures >= max_fail:
            now_mono = time.monotonic()
            if now_mono - conn.last_recovery_ts >= 60.0:
                logger.warning(
                    "Watchdog triggered for %s (%s) after %d failures — resetting USB & rebinding by serial",
                    conn.name,
                    conn.port,
                    conn.consecutive_failures,
                )
                self.recover_inverter(conn.inv_id)
                tel.active_port = conn.port

        if not conn.initialized_info:
            ok_id, p_id = conn.query("QID")
            if ok_id and is_valid_voltronic_serial(p_id):
                conn.serial_number = p_id.strip()
            ok_fw, p_fw = conn.query("QVFW")
            if ok_fw and p_fw.strip() != "NAK":
                conn.firmware_main = p_fw.strip()
            # Query QVFW3 first for Remote Panel / Display CPU firmware (Axpert MAX / MKS2),
            # falling back to QVFW2 only if QVFW3 returns NAK (older models), never displaying literal 'NAK'
            ok_fw3, p_fw3 = conn.query("QVFW3")
            if ok_fw3 and p_fw3.strip() and p_fw3.strip() != "NAK":
                conn.firmware_panel = p_fw3.strip()
            else:
                ok_fw2, p_fw2 = conn.query("QVFW2")
                if ok_fw2 and p_fw2.strip() and p_fw2.strip() != "NAK":
                    conn.firmware_panel = p_fw2.strip()
            # Query supported AC & Total charge current steps (QMUCHGCR / QMCHGCR)
            ok_ac_s, p_ac_s = conn.query("QMUCHGCR")
            if ok_ac_s and p_ac_s.strip() != "NAK":
                steps = parse_charge_amp_list(p_ac_s)
                if steps:
                    self._ac_amp_steps[conn.inv_id] = steps
            ok_tot_s, p_tot_s = conn.query("QMCHGCR")
            if ok_tot_s and p_tot_s.strip() != "NAK":
                steps = parse_charge_amp_list(p_tot_s)
                if steps:
                    self._tot_amp_steps[conn.inv_id] = steps
            if ok_id or ok_fw:
                conn.initialized_info = True

        tel.serial_number = conn.serial_number
        tel.firmware_main = conn.firmware_main
        tel.firmware_panel = conn.firmware_panel

        ok, payload = conn.query("QPIGS")
        if not ok:
            tel.last_error = f"QPIGS failed: {payload}"
            return tel

        try:
            qpigs = parse_qpigs(payload)
        except Exception as exc:
            tel.last_error = f"QPIGS parse error: {exc}"
            return tel

        tel.connected = True
        tel.grid_voltage = qpigs["grid_voltage"]
        tel.grid_frequency = qpigs["grid_frequency"]
        tel.ac_output_voltage = qpigs["ac_output_voltage"]
        tel.ac_output_frequency = qpigs["ac_output_frequency"]
        tel.ac_output_apparent_va = qpigs["ac_output_apparent_va"]
        tel.ac_output_active_w = qpigs["ac_output_active_w"]
        tel.load_percent = qpigs["load_percent"]
        tel.bus_voltage = qpigs["bus_voltage"]
        tel.battery_voltage = qpigs["battery_voltage"]
        tel.battery_charge_amps = qpigs["battery_charge_amps"]
        tel.battery_discharge_amps = qpigs["battery_discharge_amps"]
        tel.battery_soc = qpigs["battery_soc"]
        tel.heatsink_temp_c = qpigs["heatsink_temp_c"]
        tel.pv1_voltage = qpigs["pv1_voltage"]
        tel.pv1_current = qpigs["pv1_current"]
        tel.pv1_watts = qpigs["pv1_watts"]
        tel.scc_battery_voltage = qpigs.get("scc_battery_voltage", 0.0)
        tel.consecutive_failures = conn.consecutive_failures

        # Optional dual-MPPT PV2 (Axpert MAX / MKS2)
        ok2, p2 = conn.query("QPIGS2")
        if ok2 and p2 != "NAK":
            try:
                qpigs2 = parse_qpigs2(p2)
                tel.pv2_current = qpigs2["pv2_current"]
                tel.pv2_voltage = qpigs2["pv2_voltage"]
                tel.pv2_watts = qpigs2["pv2_watts"]
            except Exception:
                pass

        # Mode
        ok_m, p_m = conn.query("QMOD")
        if ok_m:
            code, label = parse_qmod(p_m)
            tel.work_mode_code = code
            tel.work_mode = label

        # Estimate grid watts when in Line/Bypass mode
        if tel.work_mode_code in ("L", "Y"):
            batt_charge_w = max(0.0, tel.battery_watts)
            tel.grid_watts = max(0.0, round(tel.ac_output_active_w + batt_charge_w - tel.total_pv_watts, 1))
        else:
            tel.grid_watts = 0.0

        # Live warnings & faults
        ok_w, p_w = conn.query("QPIWS")
        if ok_w:
            tel.alarms = parse_qpiws(p_w)

        # Refresh QPIRI + QFLAG every 5 polls
        if self._poll_counter % 5 == 0 or conn.inv_id not in self._last_qpiri:
            ok_r, p_r = conn.query("QPIRI")
            if ok_r and p_r.strip() != "NAK":
                parsed_r = parse_qpiri(p_r)
                if parsed_r:
                    self._last_qpiri[conn.inv_id] = parsed_r
            ok_fl, p_fl = conn.query("QFLAG")
            if ok_fl and p_fl.strip() != "NAK":
                self._last_qflag[conn.inv_id] = parse_qflag(p_fl)

        # Dynamically detect Parallel HS (Master) vs Parallel SL (Slave) via QPGS1 (1-indexed parallel unit #1 = HS)
        # Cached in self._parallel_master_sn so it never flickers between polls.
        main_count = sum(1 for c in self.conns if c.role == "main")
        if conn.role != "main" or main_count <= 1:
            tel.parallel_role = "Single"
        else:
            if self._poll_counter % 15 == 1 or conn.inv_id not in self._parallel_master_sn:
                ok_pg1, p_pg1 = conn.query("QPGS1")
                if ok_pg1 and p_pg1.strip() != "NAK":
                    try:
                        pg1 = parse_qpgs(p_pg1)
                        sn1 = str(pg1.get("serial_number") or "").strip()
                        if is_valid_voltronic_serial(sn1):
                            self._parallel_master_sn[conn.inv_id] = sn1
                    except Exception:
                        pass
            master_sn = self._parallel_master_sn.get(conn.inv_id, "")
            if master_sn and is_valid_voltronic_serial(conn.serial_number):
                tel.parallel_role = "Parallel HS" if master_sn == conn.serial_number else "Parallel SL"
            else:
                tel.parallel_role = "Parallel"

        qpiri = self._last_qpiri.get(conn.inv_id, {})
        if qpiri:
            tel.settings_synced = True
            tel.output_priority = qpiri.get("output_priority", tel.output_priority)
            tel.charger_priority = qpiri.get("charger_priority", tel.charger_priority)
            tel.max_ac_charge_amps = qpiri.get("max_ac_charge_amps", tel.max_ac_charge_amps)
            tel.max_total_charge_amps = qpiri.get("max_total_charge_amps", tel.max_total_charge_amps)
            tel.bulk_voltage = qpiri.get("bulk_voltage", tel.bulk_voltage)
            tel.float_voltage = qpiri.get("float_voltage", tel.float_voltage)
            tel.back_to_grid_voltage = qpiri.get("back_to_grid_voltage", tel.back_to_grid_voltage)
            tel.back_to_discharge_voltage = qpiri.get("back_to_discharge_voltage", tel.back_to_discharge_voltage)
        qflag = self._last_qflag.get(conn.inv_id, {})
        if qflag:
            if "u" in qflag:
                tel.overload_restart_enabled = qflag["u"]
            if "v" in qflag:
                tel.overtemp_restart_enabled = qflag["v"]
        tel.supported_ac_charge_amps = self._ac_amp_steps.get(
            conn.inv_id, [2, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150]
        )
        tel.supported_total_charge_amps = self._tot_amp_steps.get(
            conn.inv_id, [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150]
        )

        return tel

    def _fill_offline_via_parallel_bus(self, inv_list: List[InverterTelemetry]) -> None:
        """
        If any parallel inverter's USB port is offline but another parallel inverter is online,
        query QPGS0..QPGSn on the online unit to recover real live telemetry over the parallel comms bus,
        matched strictly by hardware serial number.
        """
        offline_by_sn: Dict[str, InverterTelemetry] = {}
        for tel in inv_list:
            if not tel.connected and tel.role == "main":
                sn = (tel.pinned_serial or tel.serial_number or "").strip()
                if is_valid_voltronic_serial(sn):
                    offline_by_sn[sn] = tel
        if not offline_by_sn:
            return

        online_main_ids = {t.inverter_id for t in inv_list if t.connected and t.role == "main"}
        donor = next((c for c in self.conns if c.inv_id in online_main_ids), None)
        if donor is None:
            return

        max_slot = min(9, max(len(self.conns), 6))
        for slot in range(max_slot):
            if not offline_by_sn:
                break
            ok, payload = donor.query(f"QPGS{slot}", timeout=1.0)
            if not ok or not payload or payload.strip() == "NAK":
                continue
            try:
                pg = parse_qpgs(payload)
            except Exception:
                continue
            if not pg.get("parallel_exists"):
                continue
            sn = str(pg.get("serial_number") or "").strip()
            if sn not in offline_by_sn:
                continue
            tel = offline_by_sn.pop(sn)
            tel.connected = True
            tel.via_parallel_bus = True
            tel.serial_number = sn
            tel.work_mode_code = pg["work_mode_code"]
            tel.work_mode = QMOD_MAP.get(pg["work_mode_code"], pg["work_mode_code"])
            tel.fault_code = pg["fault_code"]
            tel.grid_voltage = pg["grid_voltage"]
            tel.grid_frequency = pg["grid_frequency"]
            tel.ac_output_voltage = pg["ac_output_voltage"]
            tel.ac_output_frequency = pg["ac_output_frequency"]
            tel.ac_output_apparent_va = pg["ac_output_apparent_va"]
            tel.ac_output_active_w = pg["ac_output_active_w"]
            tel.load_percent = pg["load_percent"]
            tel.battery_voltage = pg["battery_voltage"]
            tel.battery_charge_amps = pg["battery_charge_amps"]
            tel.battery_discharge_amps = pg["battery_discharge_amps"]
            tel.battery_soc = pg["battery_soc"]
            tel.pv1_voltage = pg["pv1_voltage"]
            tel.pv1_current = pg["pv1_current"]
            tel.pv1_watts = pg["pv1_watts"]
            tel.pv2_voltage = pg["pv2_voltage"]
            tel.pv2_current = pg["pv2_current"]
            tel.pv2_watts = pg["pv2_watts"]
            # Estimate grid watts in Line/Bypass mode from load + battery charge - PV
            if tel.work_mode_code in ("L", "Y"):
                batt_w = tel.battery_net_amps * tel.battery_voltage
                tel.grid_watts = round(max(0.0, tel.ac_output_active_w + batt_w - tel.total_pv_watts), 1)
            else:
                tel.grid_watts = 0.0
            tel.parallel_role = pg.get("parallel_role") or "Parallel"
            if tel.active_port == "parallel_bus":
                tel.active_port = f"Parallel Bus (via Inv {donor.inv_id})"
                tel.last_error = ""
            else:
                tel.last_error = f"USB offline — live telemetry via parallel bus (Inverter {donor.inv_id})"

    def poll(self) -> SystemTelemetry:
        self._poll_counter += 1
        inv_list: List[InverterTelemetry] = []
        seen_ports: Dict[str, int] = {}
        seen_serials: Dict[str, int] = {}

        for c in self.conns:
            if c.transport == "parallel_bus":
                inv_list.append(
                    InverterTelemetry(
                        inverter_id=c.inv_id,
                        name=c.name,
                        connected=False,
                        active_port="parallel_bus",
                        pinned_serial=c.pinned_serial,
                        serial_number=c.serial_number,
                        rated_ac_w=c.rated_ac_w,
                        max_pv_w=c.max_pv_w,
                        role=c.role,
                        group_name=c.group_name,
                        work_mode="Waiting for Parallel Bus",
                        via_parallel_bus=True,
                    )
                )
                continue
            port_key = (c.port or "").strip()
            if port_key and port_key in seen_ports:
                inv_list.append(
                    InverterTelemetry(
                        inverter_id=c.inv_id,
                        name=c.name,
                        connected=False,
                        active_port=c.port,
                        pinned_serial=c.pinned_serial,
                        role=c.role,
                        group_name=c.group_name,
                        work_mode="Offline",
                        last_error=f"Duplicate port {c.port} (already assigned to Inverter {seen_ports[port_key]})",
                    )
                )
                continue
            if port_key:
                seen_ports[port_key] = c.inv_id

            tel = self._poll_one(c)
            if tel.connected and tel.serial_number:
                if tel.serial_number in seen_serials:
                    tel.connected = False
                    tel.ac_output_active_w = 0.0
                    tel.grid_watts = 0.0
                    tel.pv1_watts = 0.0
                    tel.pv2_watts = 0.0
                    tel.load_percent = 0.0
                    tel.work_mode = "Offline"
                    tel.last_error = f"Duplicate serial {tel.serial_number} (already read on Inverter {seen_serials[tel.serial_number]})"
                else:
                    seen_serials[tel.serial_number] = c.inv_id
            inv_list.append(tel)

        self._fill_offline_via_parallel_bus(inv_list)
        connected = [i for i in inv_list if i.connected]

        all_alarms: List[Dict[str, Any]] = []
        for inv in inv_list:
            for a in inv.alarms:
                all_alarms.append(
                    {
                        "inverter_id": inv.inverter_id,
                        "inverter_name": inv.name,
                        "code": a.code,
                        "severity": a.severity,
                        "description": a.description,
                    }
                )

        sys_tel = SystemTelemetry(
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            driver=self.driver_name,
            inverters=inv_list,
            total_grid_w=sum(i.grid_watts for i in connected),
            total_load_w=sum(i.ac_output_active_w for i in connected),
            total_pv_w=sum(i.total_pv_watts for i in connected),
            total_battery_w=sum(i.battery_watts for i in connected),
            battery_voltage=round(sum(i.battery_voltage for i in connected) / len(connected), 2) if connected else 0.0,
            battery_amps=round(sum(i.battery_net_amps for i in connected), 2),
            battery_soc=round(sum(i.battery_soc for i in connected) / len(connected), 1) if connected else 0.0,
            grid_voltage=round(max((i.grid_voltage for i in connected), default=0.0), 1),
            grid_frequency=round(max((i.grid_frequency for i in connected), default=0.0), 2),
            max_temp_c=round(max((i.heatsink_temp_c for i in connected), default=0.0), 1),
            system_mode=connected[0].work_mode if connected else "Disconnected",
            active_alarms=all_alarms,
        )
        return sys_tel

    def _broadcast(
        self,
        pi30_cmd: str,
        inverter_id: Optional[int] = None,
        role: Optional[str] = None,
    ) -> Tuple[bool, str]:
        targets = [
            c
            for c in self.conns
            if (inverter_id is None or c.inv_id == inverter_id)
            and (role is None or c.role == role)
        ]
        if not targets:
            return False, f"No matching inverters (id={inverter_id}, role={role})"
        results = []
        all_ok = True
        for conn in targets:
            ok, payload = conn.query(pi30_cmd)
            if not ok or payload.strip() != "ACK":
                all_ok = False
            results.append(f"Inv{conn.inv_id}:{payload}")
        # Force QPIRI refresh next poll
        self._last_qpiri.clear()
        return all_ok, ", ".join(results)

    def set_output_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        cmd = OUTPUT_PRIORITY_TO_PI30.get(mode.upper())
        if not cmd:
            return False, f"Unsupported output mode: {mode}"
        return self._broadcast(cmd, inverter_id, role=role)

    def set_charger_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        cmd = CHARGER_PRIORITY_TO_PI30.get(mode.upper())
        if not cmd:
            return False, f"Unsupported charger mode: {mode}"
        return self._broadcast(cmd, inverter_id, role=role)

    def _prefer_4digit_charge_cmd(self, inverter_id: Optional[int] = None) -> bool:
        """
        On PI30MAX / high-power (>=100A) models like Axpert MAX / MKS2-11000, the removable
        display MCU can falsely ACK 3-digit MUCHGC080 while ignoring it; 4-digit MUCHGC0080
        is required so try 4-digit first on PI30MAX / >=100A units!
        """
        drv = str(self.hardware_cfg.get("driver") or "").lower()
        if drv == "voltronic_pi30max":
            return True
        for inv_id, steps in self._ac_amp_steps.items():
            if (inverter_id is None or inv_id == inverter_id) and any(s >= 100 for s in steps):
                return True
        for inv_id, steps in self._tot_amp_steps.items():
            if (inverter_id is None or inv_id == inverter_id) and any(s >= 100 for s in steps):
                return True
        return False

    def set_max_ac_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        amps_clamped = max(2, min(150, int(amps)))
        # PI30MAX / >=100A models require 4-digit MUCHGC0080 first; older 5kW PI30 uses 3-digit MUCHGC060 first
        if self._prefer_4digit_charge_cmd(inverter_id):
            variants = [f"MUCHGC{amps_clamped:04d}", f"MUCHGC{amps_clamped:03d}", f"MUCHGC0,{amps_clamped:03d}"]
        else:
            variants = [f"MUCHGC{amps_clamped:03d}", f"MUCHGC{amps_clamped:04d}", f"MUCHGC0,{amps_clamped:03d}"]
        last_msg = ""
        for cmd in variants:
            ok, msg = self._broadcast(cmd, inverter_id, role=role)
            if ok:
                return True, f"{cmd} -> {msg}"
            last_msg = f"{cmd} -> {msg}"
            if "NAK" not in msg:
                break  # Transport/timeout error, don't retry other formats
        return False, last_msg

    def set_max_total_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        amps_clamped = max(10, min(200, int(amps)))
        if self._prefer_4digit_charge_cmd(inverter_id):
            variants = [f"MNCHGC{amps_clamped:04d}", f"MNCHGC{amps_clamped:03d}", f"MNCHGC0,{amps_clamped:03d}"]
        else:
            variants = [f"MNCHGC{amps_clamped:03d}", f"MNCHGC{amps_clamped:04d}", f"MNCHGC0,{amps_clamped:03d}"]
        last_msg = ""
        for cmd in variants:
            ok, msg = self._broadcast(cmd, inverter_id, role=role)
            if ok:
                return True, f"{cmd} -> {msg}"
            last_msg = f"{cmd} -> {msg}"
            if "NAK" not in msg:
                break
        return False, last_msg

    def set_bulk_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        return self._broadcast(f"PCVV{volts:04.1f}", inverter_id, role=role)

    def set_float_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        return self._broadcast(f"PBFT{volts:04.1f}", inverter_id, role=role)

    def set_back_to_grid_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        return self._broadcast(f"PBCV{volts:04.1f}", inverter_id, role=role)

    def set_back_to_discharge_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        return self._broadcast(f"PBDV{volts:04.1f}", inverter_id, role=role)

    def send_raw_command(self, cmd: str, inverter_id: int = 1) -> Tuple[bool, str]:
        targets = [c for c in self.conns if c.inv_id == inverter_id]
        if not targets:
            return False, f"Inverter {inverter_id} not found"
        if targets[0].transport == "parallel_bus":
            return (
                False,
                f"Inverter {inverter_id} is communicating via the Parallel Bus (no direct USB link). "
                "Raw commands require a direct USB/serial connection — select a USB-connected inverter "
                "or query QPGS0..QPGS8 on a USB-connected unit.",
            )
        return targets[0].query(cmd)

    def set_auto_restart(
        self,
        overload_restart: Optional[bool] = None,
        overtemp_restart: Optional[bool] = None,
        inverter_id: Optional[int] = None,
        role: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Toggle Voltronic PI30 auto-restart on transient overload (u) or over-temp (v)."""
        msgs = []
        all_ok = True
        if overload_restart is not None:
            cmd = "PEu" if overload_restart else "PDu"
            ok, msg = self._broadcast(cmd, inverter_id, role=role)
            all_ok = all_ok and ok
            msgs.append(f"{cmd}:{msg}")
        if overtemp_restart is not None:
            cmd = "PEv" if overtemp_restart else "PDv"
            ok, msg = self._broadcast(cmd, inverter_id, role=role)
            all_ok = all_ok and ok
            msgs.append(f"{cmd}:{msg}")
        return all_ok, "; ".join(msgs) or "No flags changed"

    def resync_settings(self, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        """Clear cached QPIRI/QFLAG/amp steps so next poll immediately fetches fresh hardware values."""
        if inverter_id is None:
            self._last_qpiri.clear()
            self._last_qflag.clear()
            self._ac_amp_steps.clear()
            self._tot_amp_steps.clear()
            for c in self.conns:
                c.initialized_info = False
        else:
            self._last_qpiri.pop(inverter_id, None)
            self._last_qflag.pop(inverter_id, None)
            self._ac_amp_steps.pop(inverter_id, None)
            self._tot_amp_steps.pop(inverter_id, None)
            for c in self.conns:
                if c.inv_id == inverter_id:
                    c.initialized_info = False
        return True, "Forced hardware resync triggered"

    def set_advanced_features(
        self,
        features: Dict[str, Any],
        inverter_id: Optional[int] = None,
        role: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Apply PI30 / PI30MAX model-specific controls:
          - Dual AC Output (Secondary Output L2): cutoff Voltage (PLDV/PBLV), cutoff SOC (PLDS/PBLS), discharge timer (PLDT)
          - Low DC Battery Cut-Off Voltage: PSDV<nn.n>
          - AC Input Range: PGR00 (Appliance) / PGR01 (UPS)
          - Battery Equalization: PBEQE1/0, PBEQV<nn.nn>, PBEQT<nnn>
          - QFLAG toggles: buzzer (a), overload_bypass (b), power_saving (j), lcd_auto_return (k), lcd_backlight (x), fault_record (z)
          - RGB LED Ring: PLEDE1/0
        """
        msgs: List[str] = []
        all_ok = True

        def _try_variants(variants: List[str], label: str) -> None:
            nonlocal all_ok
            last_m = ""
            for cmd in variants:
                ok, msg = self._broadcast(cmd, inverter_id, role=role)
                if ok:
                    msgs.append(f"{label}({cmd}):OK")
                    return
                last_m = f"{cmd}:{msg}"
                if "NAK" not in msg:
                    break
            all_ok = False
            msgs.append(f"{label}({last_m})")

        if features.get("dual_output_cutoff_v") is not None:
            v = float(features["dual_output_cutoff_v"])
            _try_variants([f"PLDV{v:04.1f}", f"PBLV{v:04.1f}"], "DualOutV")
        if features.get("dual_output_cutoff_soc") is not None:
            soc = max(0, min(100, int(features["dual_output_cutoff_soc"])))
            _try_variants([f"PLDS{soc:03d}", f"PBLS{soc:03d}"], "DualOutSOC")
        if features.get("dual_output_timer_min") is not None:
            mins = max(0, min(999, int(features["dual_output_timer_min"])))
            _try_variants([f"PLDT{mins:03d}"], "DualOutTimer")

        if features.get("low_dc_cutoff_v") is not None:
            v = float(features["low_dc_cutoff_v"])
            _try_variants([f"PSDV{v:04.1f}"], "LowDCCutoff")

        if features.get("ac_input_range") in ("appliance", "ups"):
            cmd = "PGR00" if features["ac_input_range"] == "appliance" else "PGR01"
            _try_variants([cmd], "ACRange")

        if features.get("eq_enabled") is not None:
            _try_variants(["PBEQE1" if features["eq_enabled"] else "PBEQE0"], "EqEnable")
        if features.get("eq_voltage") is not None:
            v = float(features["eq_voltage"])
            _try_variants([f"PBEQV{v:05.2f}"], "EqVolt")
        if features.get("eq_time_min") is not None:
            t = max(5, min(900, int(features["eq_time_min"])))
            _try_variants([f"PBEQT{t:03d}"], "EqTime")

        qflag_map = {
            "buzzer": "a",
            "overload_bypass": "b",
            "power_saving": "j",
            "lcd_auto_return": "k",
            "lcd_backlight": "x",
            "fault_record": "z",
        }
        for key, letter in qflag_map.items():
            if features.get(key) is not None:
                cmd = f"PE{letter}" if features[key] else f"PD{letter}"
                _try_variants([cmd], key)

        if features.get("rgb_led_enabled") is not None:
            _try_variants(["PLEDE1" if features["rgb_led_enabled"] else "PLEDE0"], "RGBLed")

        if features.get("dual_ac_input_priority") in ("grid_first", "gen_first", "auto"):
            pri_map = {"grid_first": "00", "gen_first": "01", "auto": "02"}
            code = pri_map[features["dual_ac_input_priority"]]
            _try_variants([f"PACIP{code}", f"PGENP{code}"], "DualACInput")

        return all_ok, "; ".join(msgs) if msgs else "No advanced features changed"
