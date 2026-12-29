from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from openicm.drivers.base import AlarmItem, InverterDriver, InverterTelemetry, SystemTelemetry
from openicm.drivers.voltronic_pi30 import _PI30PortConnection, crc16_xmodem, is_valid_voltronic_serial
from openicm.drivers.usb_manager import list_candidate_ports, match_inverters_by_serial, reset_usb_device_by_port

logger = logging.getLogger("openicm.pi16_17")

PI16_17_MOD_MAP = {
    "00": ("P", "Power On"),
    "01": ("S", "Standby"),
    "02": ("Y", "Bypass"),
    "03": ("B", "Battery"),
    "04": ("F", "Fault"),
    "05": ("L", "Hybrid (Line)"),
    "06": ("L", "Charge"),
}


def build_pi16_17_command(cmd: str, use_crc: bool = True, is_set: bool = False) -> bytes:
    """
    Build a Voltronic PI16 (no CRC) or PI17 (CRC-16 XMODEM) frame:
      PI16: ^P<len3><CMD><CR>  (len3 = len(CMD) + 1)
      PI17: ^P<len3><CMD><CRC16><CR>  (len3 = len(CMD) + 3)
    """
    raw_cmd = cmd.strip()
    if raw_cmd.startswith("^P") or raw_cmd.startswith("^S"):
        body = raw_cmd.encode("ascii")
    else:
        prefix = "^S" if is_set else "^P"
        length = len(raw_cmd) + (3 if use_crc else 1)
        body = f"{prefix}{length:03d}{raw_cmd}".encode("ascii")
    if use_crc:
        return body + crc16_xmodem(body) + b"\r"
    return body + b"\r"


def parse_pi16_17_response(raw: bytes) -> Tuple[bool, str]:
    """Parse PI16/PI17 response (^D<len3><comma-fields>[CRC]<CR>, ^1 ACK, ^0 NAK)."""
    if not raw or b"\r" not in raw:
        return False, "Incomplete PI16/PI17 response"
    frame = raw.split(b"\r", 1)[0]
    if len(frame) < 2 or not frame.startswith(b"^"):
        return False, "Missing '^' response header"

    payload_bytes = frame
    if len(frame) >= 4:
        body, rx_crc = frame[:-2], frame[-2:]
        if crc16_xmodem(body) == rx_crc:
            payload_bytes = body

    text = payload_bytes.decode("ascii", errors="ignore").strip()
    if text.startswith("^1"):
        return True, "ACK"
    if text.startswith("^0"):
        return False, "NAK"
    if text.startswith("^D") and len(text) >= 5:
        return True, text[5:]
    return True, text


def parse_pi16_17_gs(payload: str) -> Dict[str, Any]:
    """
    Parse Voltronic PI16 / PI17 InfiniSolar GS (General Status) response:
    PV1_V*10, PV2_V*10, PV1_A*100, PV2_A*100, Batt_V*10, Batt_SOC, Batt_A*10 (signed),
    Grid_V_R*10, Grid_V_S*10, Grid_V_T*10, Grid_Hz*100, Grid_A_R*10, Grid_A_S*10, Grid_A_T*10,
    Out_V_R*10, Out_V_S*10, Out_V_T*10, Out_Hz*100, ... Inner_Temp, Max_Temp
    """
    parts = [p.strip() for p in payload.split(",")]
    if len(parts) < 15:
        raise ValueError(f"PI16/17 GS expected >= 15 fields, got {len(parts)}")

    def fscale(idx: int, div: float) -> float:
        if idx >= len(parts) or not parts[idx]:
            return 0.0
        try:
            return round(float(parts[idx]) / div, 2)
        except ValueError:
            return 0.0

    pv1_v = fscale(0, 10.0)
    pv2_v = fscale(1, 10.0)
    pv1_a = fscale(2, 100.0)
    pv2_a = fscale(3, 100.0)
    batt_v = fscale(4, 10.0)
    batt_soc = fscale(5, 1.0)
    batt_a = fscale(6, 10.0)
    grid_v = fscale(7, 10.0)
    grid_hz = fscale(10, 100.0)
    out_v = fscale(14, 10.0)
    out_hz = fscale(17, 100.0) if len(parts) > 17 else grid_hz
    temp_c = fscale(22, 1.0) if len(parts) > 22 else (fscale(21, 1.0) if len(parts) > 21 else 0.0)

    return {
        "pv1_voltage": pv1_v,
        "pv2_voltage": pv2_v,
        "pv1_current": pv1_a,
        "pv2_current": pv2_a,
        "pv1_watts": round(pv1_v * pv1_a, 1),
        "pv2_watts": round(pv2_v * pv2_a, 1),
        "battery_voltage": batt_v,
        "battery_soc": batt_soc,
        "battery_charge_amps": max(0.0, batt_a),
        "battery_discharge_amps": max(0.0, -batt_a),
        "grid_voltage": grid_v,
        "grid_frequency": grid_hz,
        "ac_output_voltage": out_v if out_v > 0 else grid_v,
        "ac_output_frequency": out_hz if out_hz > 0 else grid_hz,
        "heatsink_temp_c": temp_c,
    }


def parse_pi16_17_ps(payload: str) -> Dict[str, Any]:
    """Parse PI16/PI17 PS (Power Status) for PV, Grid, and Output Active/Apparent power."""
    parts = [p.strip() for p in payload.split(",")]

    def fi(idx: int) -> float:
        if idx >= len(parts) or not parts[idx]:
            return 0.0
        try:
            return float(parts[idx])
        except ValueError:
            return 0.0

    # PS layout: PV1_W, PV2_W, Grid_W_R, Grid_W_S, Grid_W_T, Grid_W_Total,
    #            Out_W_R, Out_W_S, Out_W_T, Out_W_Total, Out_VA_Total, Load_Pct
    return {
        "pv1_watts": fi(0),
        "pv2_watts": fi(1),
        "grid_watts": max(0.0, fi(5)) if len(parts) > 5 else max(0.0, fi(2)),
        "ac_output_active_w": max(0.0, fi(9)) if len(parts) > 9 else max(0.0, fi(6)),
        "ac_output_apparent_va": max(0.0, fi(10)) if len(parts) > 10 else max(0.0, fi(7)),
        "load_percent": max(0.0, fi(11)) if len(parts) > 11 else 0.0,
    }


class _PI1617PortConnection(_PI30PortConnection):
    def __init__(self, cfg: Dict[str, Any], use_crc: bool = True):
        super().__init__(cfg)
        self.use_crc = use_crc

    def query_proto(self, cmd: str, is_set: bool = False, timeout: float = 2.0) -> Tuple[bool, str]:
        frame = build_pi16_17_command(cmd, use_crc=self.use_crc, is_set=is_set)
        with self._lock:
            try:
                if self.transport == "hidraw":
                    import os
                    if self._hid_fd is None:
                        self._hid_fd = os.open(self.port, os.O_RDWR | os.O_NONBLOCK)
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
                        import serial as _serial
                        self._ser = _serial.Serial(port=self.port, baudrate=self.baudrate, timeout=timeout, write_timeout=timeout)
                    self._ser.reset_input_buffer()
                    self._ser.write(frame)
                    self._ser.flush()
                    raw = self._ser.read_until(b"\r")
                ok, payload = parse_pi16_17_response(raw)
                if ok:
                    self.consecutive_failures = 0
                else:
                    self.consecutive_failures += 1
                return ok, payload
            except Exception as exc:
                self.consecutive_failures += 1
                self._close_unlocked()
                return False, str(exc)


class VoltronicPI16PI17Driver(InverterDriver):
    """Voltronic PI16 (InfiniSolar 3kW/10kW Classic) & PI17 (InfiniSolar E / Plus / Super / 3-Phase) driver."""

    def __init__(self, hardware_cfg: Dict[str, Any], protocol: str = "pi17"):
        self.hardware_cfg = hardware_cfg
        self.protocol = protocol.lower()
        self.use_crc = self.protocol != "pi16"
        self.driver_name = f"voltronic_{self.protocol}"
        self.conns: List[_PI1617PortConnection] = [
            _PI1617PortConnection(cfg, use_crc=self.use_crc) for cfg in hardware_cfg.get("inverters", [])
        ]

    def connect(self) -> None:
        if any(c.pinned_serial for c in self.conns):
            self._rebind_by_serial()
        for conn in self.conns:
            try:
                conn.open()
            except Exception as exc:
                logger.warning("%s could not open %s (%s): %s", self.protocol.upper(), conn.name, conn.port, exc)

    def disconnect(self) -> None:
        for conn in self.conns:
            conn.close()

    def _probe_port_info(self, port: str, transport: str) -> Optional[Dict[str, Any]]:
        probe = _PI1617PortConnection(
            {"id": 0, "name": "probe", "port": port, "baudrate": 2400, "transport": transport},
            use_crc=self.use_crc,
        )
        try:
            probe.open()
            ok, payload = probe.query_proto("ID", timeout=1.0)
            if not ok or not is_valid_voltronic_serial(payload):
                time.sleep(0.25)
                ok, payload = probe.query_proto("ID", timeout=1.0)
            if ok and is_valid_voltronic_serial(payload):
                sn = payload.strip()
                rated_ac_w = 0.0
                ok_r, p_r = probe.query_proto("PIRI", timeout=0.8)
                if ok_r and p_r:
                    parts = [x.strip() for x in p_r.split(",")]
                    try:
                        if len(parts) > 5:
                            rated_ac_w = float(parts[5])
                    except ValueError:
                        pass
                if self.protocol == "pi16":
                    guessed = "infini_plus_10k" if rated_ac_w >= 8000 else "infini_plus_3k"
                else:
                    guessed = "infini_15k_3p" if rated_ac_w >= 12000 else ("infini_10k_3p" if rated_ac_w >= 8000 else "infini_e_5k")
                return {
                    "serial_number": sn,
                    "port": port,
                    "transport": transport,
                    "rated_ac_w": rated_ac_w,
                    "guessed_model": guessed,
                }
        except Exception:
            pass
        finally:
            probe.close()
        return None

    def discover_inverters(self) -> List[Dict[str, Any]]:
        for c in self.conns:
            c.close()
        found: List[Dict[str, Any]] = []
        seen = set()
        for port, transport in list_candidate_ports():
            info = self._probe_port_info(port, transport)
            if info and info["serial_number"] not in seen:
                seen.add(info["serial_number"])
                found.append(info)
        return found

    def _rebind_by_serial(self) -> Dict[int, Tuple[str, str]]:
        found = self.discover_inverters()
        discovered_map = {item["serial_number"]: (item["port"], item["transport"]) for item in found}
        assignments = match_inverters_by_serial(self.hardware_cfg.get("inverters", []), discovered_map)
        for conn in self.conns:
            if conn.inv_id in assignments:
                new_port, new_transport = assignments[conn.inv_id]
                if new_port != conn.port or new_transport != conn.transport:
                    conn.close()
                    conn.port = new_port
                    conn.transport = new_transport
        return assignments

    def recover_inverter(self, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        """Reset stuck USB port(s) and re-bind offline PI16/PI17 inverter(s) without disturbing healthy units."""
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
            _, msg = reset_usb_device_by_port(conn.port)
            notes.append(f"Inv{conn.inv_id}: {msg}")
            conn.last_recovery_ts = time.monotonic()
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
                conn.port = new_port
                conn.transport = new_transport
                rebound += 1
            try:
                conn.open()
                conn.consecutive_failures = 0
            except Exception as exc:
                notes.append(f"Inv{conn.inv_id} reopen: {exc}")
        return True, f"Rebound {rebound} {self.protocol.upper()} inverter(s). " + "; ".join(notes)

    def _poll_one(self, conn: _PI1617PortConnection) -> InverterTelemetry:
        tel = InverterTelemetry(
            inverter_id=conn.inv_id,
            name=conn.name,
            model=f"Voltronic {self.protocol.upper()} Hybrid",
            connected=False,
            active_port=conn.port,
            pinned_serial=conn.pinned_serial,
            rated_ac_w=conn.rated_ac_w,
            max_pv_w=conn.max_pv_w,
            role=conn.role,
            group_name=conn.group_name,
        )
        if not conn.initialized_info:
            ok_id, p_id = conn.query_proto("ID")
            if ok_id and is_valid_voltronic_serial(p_id):
                conn.serial_number = p_id.strip()
            ok_fw, p_fw = conn.query_proto("VFW")
            if ok_fw and p_fw:
                conn.firmware_main = p_fw.strip()
            if ok_id or ok_fw:
                conn.initialized_info = True

        tel.serial_number = conn.serial_number
        tel.firmware_main = conn.firmware_main

        ok_gs, p_gs = conn.query_proto("GS")
        if not ok_gs:
            tel.last_error = f"{self.protocol.upper()} GS failed: {p_gs}"
            return tel

        try:
            gs = parse_pi16_17_gs(p_gs)
        except Exception as exc:
            tel.last_error = f"{self.protocol.upper()} GS parse error: {exc}"
            return tel

        tel.connected = True
        tel.pv1_voltage = gs["pv1_voltage"]
        tel.pv2_voltage = gs["pv2_voltage"]
        tel.pv1_current = gs["pv1_current"]
        tel.pv2_current = gs["pv2_current"]
        tel.pv1_watts = gs["pv1_watts"]
        tel.pv2_watts = gs["pv2_watts"]
        tel.battery_voltage = gs["battery_voltage"]
        tel.battery_soc = gs["battery_soc"]
        tel.battery_charge_amps = gs["battery_charge_amps"]
        tel.battery_discharge_amps = gs["battery_discharge_amps"]
        tel.grid_voltage = gs["grid_voltage"]
        tel.grid_frequency = gs["grid_frequency"]
        tel.ac_output_voltage = gs["ac_output_voltage"]
        tel.ac_output_frequency = gs["ac_output_frequency"]
        tel.heatsink_temp_c = gs["heatsink_temp_c"]
        tel.consecutive_failures = conn.consecutive_failures

        ok_ps, p_ps = conn.query_proto("PS")
        if ok_ps and p_ps:
            try:
                ps = parse_pi16_17_ps(p_ps)
                if ps["pv1_watts"] > 0:
                    tel.pv1_watts = ps["pv1_watts"]
                if ps["pv2_watts"] > 0:
                    tel.pv2_watts = ps["pv2_watts"]
                tel.grid_watts = ps["grid_watts"]
                tel.ac_output_active_w = ps["ac_output_active_w"]
                tel.ac_output_apparent_va = ps["ac_output_apparent_va"]
                tel.load_percent = ps["load_percent"]
            except Exception:
                pass

        ok_m, p_m = conn.query_proto("MOD")
        if ok_m and p_m:
            code, label = PI16_17_MOD_MAP.get(p_m.strip()[:2], ("L", f"{self.protocol.upper()} Mode {p_m.strip()}"))
            tel.work_mode_code = code
            tel.work_mode = label

        ok_ws, p_ws = conn.query_proto("WS")
        if ok_ws and p_ws:
            flags = [x.strip() for x in p_ws.split(",")]
            for idx, fl in enumerate(flags):
                if fl == "1":
                    tel.alarms.append(AlarmItem(code=f"W{idx + 1:02d}", severity="warning", description=f"{self.protocol.upper()} Warning #{idx + 1}"))

        main_count = sum(1 for c in self.conns if c.role == "main")
        tel.parallel_role = "Single" if (conn.role != "main" or main_count <= 1) else "Parallel"
        return tel

    def _fill_offline_via_parallel_bus(self, inv_list: List[InverterTelemetry]) -> None:
        """Best-effort PGS0..PGSn parallel-bus fallback for PI17 parallel-card setups."""
        if self.protocol == "pi16":
            return
        offline_by_sn: Dict[str, InverterTelemetry] = {}
        for tel in inv_list:
            if not tel.connected and tel.role == "main":
                sn = (tel.pinned_serial or tel.serial_number or "").strip()
                if is_valid_voltronic_serial(sn):
                    offline_by_sn[sn] = tel
        if not offline_by_sn:
            return
        online_ids = {t.inverter_id for t in inv_list if t.connected and t.role == "main"}
        donor = next((c for c in self.conns if c.inv_id in online_ids), None)
        if donor is None:
            return
        for slot in range(min(9, max(len(self.conns), 6))):
            if not offline_by_sn:
                break
            ok, payload = donor.query_proto(f"PGS{slot}", timeout=1.0)
            if not ok or not payload:
                continue
            parts = [x.strip() for x in payload.split(",")]
            if len(parts) < 18 or parts[0] != "1":
                continue
            sn = parts[1]
            if sn not in offline_by_sn:
                continue
            try:
                tel = offline_by_sn.pop(sn)
                tel.connected = True
                tel.via_parallel_bus = True
                tel.serial_number = sn
                code, label = PI16_17_MOD_MAP.get(parts[2][:2], ("L", f"{self.protocol.upper()} Mode {parts[2]}"))
                tel.work_mode_code = code
                tel.work_mode = label
                tel.fault_code = parts[3]
                tel.grid_voltage = round(float(parts[4]) / 10.0, 1)
                tel.grid_frequency = round(float(parts[5]) / 10.0, 2)
                tel.ac_output_voltage = round(float(parts[6]) / 10.0, 1)
                tel.ac_output_frequency = round(float(parts[7]) / 10.0, 2)
                tel.ac_output_apparent_va = float(parts[8])
                tel.ac_output_active_w = float(parts[9])
                tel.load_percent = float(parts[10])
                tel.battery_voltage = round(float(parts[11]) / 10.0, 2)
                tel.battery_charge_amps = float(parts[12])
                tel.battery_soc = float(parts[13])
                tel.pv1_voltage = round(float(parts[14]) / 10.0, 1)
                if len(parts) > 25:
                    tel.pv1_current = float(parts[25])
                    tel.pv1_watts = round(tel.pv1_voltage * tel.pv1_current, 1)
                if len(parts) > 26:
                    tel.battery_discharge_amps = float(parts[26])
                tel.last_error = f"USB offline — live telemetry via parallel bus (Inverter {donor.inv_id})"
            except Exception:
                continue

    def poll(self) -> SystemTelemetry:
        inv_list: List[InverterTelemetry] = []
        seen_ports: Dict[str, int] = {}
        seen_serials: Dict[str, int] = {}
        for c in self.conns:
            port_key = (c.port or "").strip()
            if port_key and port_key in seen_ports:
                inv_list.append(
                    InverterTelemetry(
                        inverter_id=c.inv_id,
                        name=c.name,
                        model=f"Voltronic {self.protocol.upper()} Hybrid",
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
        active_alarms: List[Dict[str, Any]] = []
        for inv in inv_list:
            for a in inv.alarms:
                active_alarms.append({
                    "inverter_id": inv.inverter_id,
                    "inverter_name": inv.name,
                    "code": a.code,
                    "severity": a.severity,
                    "description": a.description,
                })

        avg_batt_v = sum(i.battery_voltage for i in connected) / len(connected) if connected else 0.0
        avg_soc = sum(i.battery_soc for i in connected) / len(connected) if connected else 0.0
        tot_batt_a = sum(i.battery_charge_amps - i.battery_discharge_amps for i in connected)
        tot_batt_w = sum(i.battery_watts for i in connected)
        avg_grid_v = sum(i.grid_voltage for i in connected) / len(connected) if connected else 0.0
        avg_grid_f = sum(i.grid_frequency for i in connected) / len(connected) if connected else 0.0

        return SystemTelemetry(
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            driver=self.driver_name,
            inverter_count=len(inv_list),
            connected_count=len(connected),
            system_mode=connected[0].work_mode if connected else "Disconnected",
            total_grid_w=round(sum(i.grid_watts for i in connected), 1),
            total_load_w=round(sum(i.ac_output_active_w for i in connected), 1),
            total_pv_w=round(sum(i.total_pv_watts for i in connected), 1),
            total_battery_w=round(tot_batt_w, 1),
            battery_voltage=round(avg_batt_v, 2),
            battery_amps=round(tot_batt_a, 2),
            battery_soc=round(avg_soc, 1),
            grid_voltage=round(avg_grid_v, 1),
            grid_frequency=round(avg_grid_f, 2),
            max_temp_c=max((i.heatsink_temp_c for i in connected), default=0.0),
            active_alarms=active_alarms,
            inverters=inv_list,
        )

    def _targets(self, inverter_id: Optional[int], role: Optional[str] = None) -> List[_PI1617PortConnection]:
        return [
            c for c in self.conns
            if (inverter_id is None or c.inv_id == inverter_id) and (role is None or c.role == role)
        ]

    def set_output_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        code_map = {"SOL": "0", "SOLAR": "0", "UTI": "1", "GRID": "1", "SBU": "2"}
        code = code_map.get(mode.upper(), "2")
        ok_all = True
        msgs: List[str] = []
        for c in self._targets(inverter_id, role):
            ok, resp = c.query_proto(f"POP{code}", is_set=True)
            ok_all = ok_all and ok
            msgs.append(f"Inv{c.inv_id}:{resp}")
        return ok_all, ", ".join(msgs)

    def set_charger_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        enable_ac = "1" if mode.upper() in ("UTILITY_AND_SOLAR", "SOLAR_AND_UTILITY", "UTILITY_FIRST") else "0"
        ok_all = True
        msgs: List[str] = []
        for c in self._targets(inverter_id, role):
            ok, resp = c.query_proto(f"EDB{enable_ac}", is_set=True)
            ok_all = ok_all and ok
            msgs.append(f"Inv{c.inv_id}:{resp}")
        return ok_all, ", ".join(msgs)

    def set_max_ac_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        ok_all = True
        msgs: List[str] = []
        for c in self._targets(inverter_id, role):
            ok, resp = c.query_proto(f"MCHGC{amps * 10:04d}", is_set=True)
            ok_all = ok_all and ok
            msgs.append(f"Inv{c.inv_id}:{resp}")
        return ok_all, ", ".join(msgs)

    def set_max_total_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        return self.set_max_ac_charge_amps(amps, inverter_id=inverter_id, role=role)

    def set_voltages(
        self,
        bulk_v: Optional[float] = None,
        float_v: Optional[float] = None,
        back_to_grid_v: Optional[float] = None,
        back_to_discharge_v: Optional[float] = None,
        inverter_id: Optional[int] = None,
        role: Optional[str] = None,
    ) -> Tuple[bool, str]:
        ok_all = True
        msgs: List[str] = []
        for c in self._targets(inverter_id, role):
            if bulk_v is not None and float_v is not None:
                ok, resp = c.query_proto(f"MCHGV{int(round(bulk_v * 10)):04d},{int(round(float_v * 10)):04d}", is_set=True)
                ok_all = ok_all and ok
                msgs.append(f"Inv{c.inv_id} MCHGV:{resp}")
        return ok_all, ", ".join(msgs) if msgs else f"No {self.protocol.upper()} voltage commands sent"

    def send_raw_command(self, cmd: str, inverter_id: int = 1) -> Tuple[bool, str]:
        for c in self.conns:
            if c.inv_id == inverter_id:
                is_set = cmd.strip().startswith("^S")
                return c.query_proto(cmd.strip(), is_set=is_set)
        return False, f"Inverter {inverter_id} not found"

    def set_advanced_features(
        self,
        features: Dict[str, Any],
        inverter_id: Optional[int] = None,
        role: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Apply PI16/PI17 Hybrid features (Grid Feed-In Enable/Disable & Max Feed-In Power)."""
        ok_all = True
        msgs: List[str] = []
        for c in self._targets(inverter_id, role):
            if features.get("grid_feed_in_enabled") is not None:
                cmd = "EDG1" if features["grid_feed_in_enabled"] else "EDG0"
                ok, resp = c.query_proto(cmd, is_set=True)
                ok_all = ok_all and ok
                msgs.append(f"Inv{c.inv_id} {cmd}:{resp}")
            if features.get("grid_feed_in_max_w") is not None:
                w = max(0, min(99999, int(features["grid_feed_in_max_w"])))
                ok, resp = c.query_proto(f"GPMP{w:06d}", is_set=True)
                ok_all = ok_all and ok
                msgs.append(f"Inv{c.inv_id} GPMP:{resp}")
        return ok_all, "; ".join(msgs) if msgs else f"No {self.protocol.upper()} features changed"
