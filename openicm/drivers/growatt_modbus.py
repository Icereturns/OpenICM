from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from openicm.drivers.base import InverterDriver, InverterTelemetry, SystemTelemetry
from openicm.drivers.modbus_rtu import ModbusRTUPort, to_s16
from openicm.drivers.models import get_model_spec
from openicm.drivers.usb_manager import list_candidate_ports, reset_usb_device_by_port

logger = logging.getLogger("openicm.driver.growatt")

GROWATT_SPF_STATUS_MAP = {
    0: ("P", "Standby"),
    1: ("P", "No Use"),
    2: ("B", "Battery"),
    3: ("F", "Fault"),
    4: ("S", "Flash"),
    5: ("B", "PV Charge"),
    6: ("L", "AC Charge"),
    7: ("L", "Combine Charge"),
    8: ("L", "Combine Charge & Bypass"),
    9: ("B", "PV Charge & Bypass"),
    10: ("L", "AC Charge & Bypass"),
    11: ("L", "Bypass"),
    12: ("B", "PV Charge & Discharge"),
}


def decode_growatt_serial(regs: List[int]) -> str:
    """Decode Growatt 5-register ASCII serial number (holding regs 23..27)."""
    raw = bytearray()
    for r in regs[:5]:
        raw.append((r >> 8) & 0xFF)
        raw.append(r & 0xFF)
    return raw.decode("ascii", errors="ignore").strip("\x00 ").strip()


def decode_growatt_spf_input_regs(regs: List[int]) -> Dict[str, Any]:
    """
    Decode Growatt SPF Off-Grid Input Registers (0..36, func 0x04):
      0=status, 1=vpv1(0.1V), 2=vpv2(0.1V), 3-4=ppv1(0.1W u32), 5-6=ppv2(0.1W u32),
      9-10=load_w(0.1W u32), 11-12=load_va(0.1VA u32), 17=batt_v(0.01V), 18=batt_soc(%),
      20=grid_v(0.1V), 21=grid_hz(0.01Hz), 22=ac_out_v(0.1V), 23=ac_out_hz(0.01Hz),
      25=inv_temp(0.1C), 27=load_pct(0.1%), 35-36=grid_w(0.1W u32)
    """
    def u32(hi: int, lo: int) -> float:
        return float(((regs[hi] << 16) | regs[lo])) if len(regs) > lo else 0.0

    status_code = regs[0] if len(regs) > 0 else 0
    pv1_v = round(regs[1] / 10.0, 1) if len(regs) > 1 else 0.0
    pv2_v = round(regs[2] / 10.0, 1) if len(regs) > 2 else 0.0
    pv1_w = round(u32(3, 4) / 10.0, 1)
    pv2_w = round(u32(5, 6) / 10.0, 1)
    load_w = round(u32(9, 10) / 10.0, 1)
    load_va = round(u32(11, 12) / 10.0, 1)
    batt_v = round(regs[17] / 100.0, 2) if len(regs) > 17 else 0.0
    batt_soc = float(regs[18]) if len(regs) > 18 else 0.0
    grid_v = round(regs[20] / 10.0, 1) if len(regs) > 20 else 0.0
    grid_hz = round(regs[21] / 100.0, 2) if len(regs) > 21 and regs[21] > 0 else 50.0
    ac_out_v = round(regs[22] / 10.0, 1) if len(regs) > 22 else grid_v
    ac_out_hz = round(regs[23] / 100.0, 2) if len(regs) > 23 and regs[23] > 0 else 50.0
    inv_temp = round(to_s16(regs[25]) / 10.0, 1) if len(regs) > 25 else 0.0
    load_pct = round(regs[27] / 10.0, 1) if len(regs) > 27 else 0.0
    grid_w = round(u32(35, 36) / 10.0, 1) if len(regs) > 36 else 0.0

    # Estimate net battery power from energy balance (positive = charging)
    net_batt_w = round((pv1_w + pv2_w + grid_w) - load_w, 1)
    net_batt_a = round(net_batt_w / batt_v, 2) if batt_v > 10.0 else 0.0

    return {
        "status_code": status_code,
        "pv1_voltage": pv1_v,
        "pv2_voltage": pv2_v,
        "pv1_watts": pv1_w,
        "pv2_watts": pv2_w,
        "ac_output_active_w": load_w,
        "ac_output_apparent_va": load_va,
        "battery_voltage": batt_v,
        "battery_soc": max(0.0, min(100.0, batt_soc)),
        "battery_charge_amps": max(0.0, net_batt_a),
        "battery_discharge_amps": max(0.0, -net_batt_a),
        "grid_voltage": grid_v,
        "grid_frequency": grid_hz,
        "ac_output_voltage": ac_out_v,
        "ac_output_frequency": ac_out_hz,
        "heatsink_temp_c": max(0.0, inv_temp),
        "load_percent": load_pct,
        "grid_watts": max(0.0, grid_w),
    }


class GrowattModbusDriver(InverterDriver):
    """Growatt SPF Off-Grid & SPH/MIN Hybrid Modbus RTU driver (Beta)."""

    driver_name = "growatt_modbus"

    def __init__(self, hardware_cfg: Dict[str, Any]):
        self.hardware_cfg = hardware_cfg
        self.units: List[Dict[str, Any]] = []
        for idx, cfg in enumerate(hardware_cfg.get("inverters", [])):
            spec = get_model_spec(cfg.get("model") or hardware_cfg.get("model"))
            self.units.append({
                "id": int(cfg.get("id", idx + 1)),
                "name": str(cfg.get("name", f"Growatt {idx + 1}")),
                "role": str(cfg.get("role", "main")),
                "group_name": str(cfg.get("group_name", "Main Bank")),
                "pinned_serial": str(cfg.get("serial_number", "")).strip(),
                "serial_number": str(cfg.get("serial_number", "")).strip(),
                "rated_ac_w": int(cfg.get("rated_ac_w") or spec.get("rated_ac_w", 5000)),
                "max_pv_w": int(cfg.get("max_pv_w") or spec.get("max_pv_w", 6000)),
                "slave_id": int(cfg.get("modbus_address", 1)),
                "bus": ModbusRTUPort(
                    port=str(cfg.get("port", f"/dev/ttyUSB{idx}")),
                    baudrate=int(cfg.get("baudrate", 9600)) or 9600,
                    slave_id=int(cfg.get("modbus_address", 1)),
                ),
                "consecutive_failures": 0,
            })

    def connect(self) -> None:
        for u in self.units:
            try:
                u["bus"].open()
            except Exception as exc:
                logger.warning("Growatt %s open failed: %s", u["name"], exc)

    def disconnect(self) -> None:
        for u in self.units:
            u["bus"].close()

    def discover_inverters(self) -> List[Dict[str, Any]]:
        self.disconnect()
        found: List[Dict[str, Any]] = []
        seen = set()
        for port, transport in list_candidate_ports():
            if transport != "serial":
                continue
            bus = ModbusRTUPort(port=port, baudrate=9600, slave_id=1)
            try:
                bus.open()
                regs = bus.read_registers(23, 5, func_code=0x03, timeout=1.2)
                if not regs:
                    time.sleep(0.25)
                    regs = bus.read_registers(23, 5, func_code=0x03, timeout=1.2)
                if regs:
                    sn = decode_growatt_serial(regs)
                    if len(sn) >= 6 and sn not in seen:
                        seen.add(sn)
                        found.append({
                            "serial_number": sn,
                            "port": port,
                            "transport": "serial",
                            "guessed_model": "growatt_spf5000es",
                        })
            except Exception:
                pass
            finally:
                bus.close()
        return found

    def recover_inverter(self, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        targets = [u for u in self.units if inverter_id is None or u["id"] == inverter_id]
        notes = []
        for u in targets:
            u["bus"].close()
            _, msg = reset_usb_device_by_port(u["bus"].port)
            notes.append(f"Inv{u['id']}: {msg}")
            try:
                u["bus"].open()
                u["consecutive_failures"] = 0
            except Exception as exc:
                notes.append(f"reopen: {exc}")
        return True, "; ".join(notes) or "OK"

    def _poll_unit(self, u: Dict[str, Any]) -> InverterTelemetry:
        tel = InverterTelemetry(
            inverter_id=u["id"],
            name=u["name"],
            model="Growatt SPF/SPH (Modbus)",
            connected=False,
            active_port=u["bus"].port,
            pinned_serial=u["pinned_serial"],
            serial_number=u["serial_number"],
            rated_ac_w=u["rated_ac_w"],
            max_pv_w=u["max_pv_w"],
            role=u["role"],
            group_name=u["group_name"],
        )
        bus: ModbusRTUPort = u["bus"]
        try:
            if not u["serial_number"]:
                sn_regs = bus.read_registers(23, 5, func_code=0x03, timeout=1.2)
                if sn_regs:
                    u["serial_number"] = decode_growatt_serial(sn_regs)
                    tel.serial_number = u["serial_number"]

            regs = bus.read_registers(0, 37, func_code=0x04, timeout=1.6)
            if not regs:
                u["consecutive_failures"] += 1
                tel.consecutive_failures = u["consecutive_failures"]
                tel.last_error = "Growatt Modbus read timeout"
                return tel

            d = decode_growatt_spf_input_regs(regs)
            u["consecutive_failures"] = 0
            tel.connected = True
            mc, ml = GROWATT_SPF_STATUS_MAP.get(d["status_code"], ("L", f"Mode {d['status_code']}"))
            tel.work_mode_code = mc
            tel.work_mode = ml
            tel.pv1_voltage = d["pv1_voltage"]
            tel.pv2_voltage = d["pv2_voltage"]
            tel.pv1_watts = d["pv1_watts"]
            tel.pv2_watts = d["pv2_watts"]
            tel.ac_output_active_w = d["ac_output_active_w"]
            tel.ac_output_apparent_va = d["ac_output_apparent_va"]
            tel.battery_voltage = d["battery_voltage"]
            tel.battery_soc = d["battery_soc"]
            tel.battery_charge_amps = d["battery_charge_amps"]
            tel.battery_discharge_amps = d["battery_discharge_amps"]
            tel.grid_voltage = d["grid_voltage"]
            tel.grid_frequency = d["grid_frequency"]
            tel.ac_output_voltage = d["ac_output_voltage"]
            tel.ac_output_frequency = d["ac_output_frequency"]
            tel.heatsink_temp_c = d["heatsink_temp_c"]
            tel.load_percent = d["load_percent"]
            tel.grid_watts = d["grid_watts"]
            tel.parallel_role = "Single" if len(self.units) <= 1 else "Parallel"
            tel.settings_synced = True
            return tel
        except Exception as exc:
            u["consecutive_failures"] += 1
            tel.consecutive_failures = u["consecutive_failures"]
            tel.last_error = f"Growatt Modbus error: {exc}"
            return tel

    def poll(self) -> SystemTelemetry:
        inv_list = [self._poll_unit(u) for u in self.units]
        connected = [i for i in inv_list if i.connected]
        return SystemTelemetry(
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            driver=self.driver_name,
            inverter_count=len(inv_list),
            connected_count=len(connected),
            system_mode=connected[0].work_mode if connected else "Disconnected",
            total_grid_w=round(sum(i.grid_watts for i in connected), 1),
            total_load_w=round(sum(i.ac_output_active_w for i in connected), 1),
            total_pv_w=round(sum(i.total_pv_watts for i in connected), 1),
            total_battery_w=round(sum(i.battery_watts for i in connected), 1),
            battery_voltage=round(sum(i.battery_voltage for i in connected) / len(connected), 2) if connected else 0.0,
            battery_amps=round(sum(i.battery_net_amps for i in connected), 2),
            battery_soc=round(sum(i.battery_soc for i in connected) / len(connected), 1) if connected else 0.0,
            grid_voltage=round(max((i.grid_voltage for i in connected), default=0.0), 1),
            grid_frequency=round(max((i.grid_frequency for i in connected), default=0.0), 2),
            max_temp_c=round(max((i.heatsink_temp_c for i in connected), default=0.0), 1),
            active_alarms=[],
            inverters=inv_list,
        )

    def _targets(self, inverter_id: Optional[int], role: Optional[str] = None) -> List[Dict[str, Any]]:
        return [u for u in self.units if (inverter_id is None or u["id"] == inverter_id) and (role is None or u["role"] == role)]

    def set_output_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        # Growatt SPF Holding Reg 1: Output Priority (0=BAT/SBU, 1=PV/SOL, 2=UTI/GRID, 3=SUB)
        code_map = {"SBU": 0, "BATTERY": 0, "SOL": 1, "SOLAR": 1, "GRID": 2, "UTI": 2, "SUB": 3}
        val = code_map.get(mode.upper(), 0)
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(1, val):
                ok_all = False
        return ok_all, f"Growatt output priority set ({mode})"

    def set_charger_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        # Growatt SPF Holding Reg 2: Charge Priority (0=CSO, 1=SNU, 2=OSO)
        code_map = {"SOLAR_FIRST": 0, "CSO": 0, "UTILITY_AND_SOLAR": 1, "SNU": 1, "UTILITY_FIRST": 1, "SOLAR_ONLY": 2, "OSO": 2}
        val = code_map.get(mode.upper(), 2)
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(2, val):
                ok_all = False
        return ok_all, f"Growatt charger priority set ({mode})"

    def set_max_ac_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        # Growatt SPF Holding Reg 38: Max AC Charge Current (A)
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(38, max(0, min(100, int(amps)))):
                ok_all = False
        return ok_all, f"Growatt max AC charge current set to {amps}A"

    def set_max_total_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        # Growatt SPF Holding Reg 34: Max Total Charge Current (A)
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(34, max(0, min(120, int(amps)))):
                ok_all = False
        return ok_all, f"Growatt max total charge current set to {amps}A"

    def set_voltages(
        self,
        bulk_v: Optional[float] = None,
        float_v: Optional[float] = None,
        back_to_grid_v: Optional[float] = None,
        back_to_discharge_v: Optional[float] = None,
        inverter_id: Optional[int] = None,
    ) -> Tuple[bool, str]:
        # Growatt SPF Holding Regs: 35=Bulk(0.1V), 36=Float(0.1V), 4=Back-to-Grid(0.1V), 5=Back-to-Batt(0.1V)
        ok_all = True
        for u in self._targets(inverter_id):
            if bulk_v is not None and not u["bus"].write_register(35, int(round(bulk_v * 10))):
                ok_all = False
            if float_v is not None and not u["bus"].write_register(36, int(round(float_v * 10))):
                ok_all = False
            if back_to_grid_v is not None and not u["bus"].write_register(4, int(round(back_to_grid_v * 10))):
                ok_all = False
            if back_to_discharge_v is not None and not u["bus"].write_register(5, int(round(back_to_discharge_v * 10))):
                ok_all = False
        return ok_all, "Growatt battery voltages updated"

    def set_bulk_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        return self.set_voltages(bulk_v=volts, inverter_id=inverter_id)

    def set_float_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        return self.set_voltages(float_v=volts, inverter_id=inverter_id)

    def set_back_to_grid_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        return self.set_voltages(back_to_grid_v=volts, inverter_id=inverter_id)

    def set_back_to_discharge_voltage(self, volts: float, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        return self.set_voltages(back_to_discharge_v=volts, inverter_id=inverter_id)

    def send_raw_command(self, cmd: str, inverter_id: int = 1) -> Tuple[bool, str]:
        """
        Read Growatt Modbus registers via:
          - READ <addr> <count>    (Holding registers, FC 0x03 — e.g. READ 23 5)
          - READ_IN <addr> <count> (Input registers, FC 0x04 — e.g. READ_IN 0 37)
          - Legacy I:<addr>:<count> / H:<addr>:<count> / R:<addr>:<count>
        """
        raw = cmd.strip().upper()
        target = next((u for u in self.units if u["id"] == inverter_id), self.units[0] if self.units else None)
        if not target:
            return False, "No Growatt inverter configured"
        tokens = [t for t in raw.replace(":", " ").split() if t]
        if len(tokens) >= 2 and tokens[0] in ("READ", "READ_IN", "I", "H", "R"):
            try:
                addr = int(tokens[1])
                cnt = int(tokens[2]) if len(tokens) > 2 else 1
            except ValueError:
                return False, "Invalid register address or count (example: READ_IN 0 37)"
            cnt = max(1, min(64, cnt))
            fc = 0x04 if tokens[0] in ("READ_IN", "I") else 0x03
            regs = target["bus"].read_registers(addr, cnt, func_code=fc)
            if regs is None:
                return False, f"Modbus timeout reading FC0{fc} reg {addr} (count {cnt})"
            end_addr = addr + len(regs) - 1
            return True, f"Reg {addr}..{end_addr} (FC0{fc}): {regs}"
        return False, "Use READ <addr> <count> (holding) or READ_IN <addr> <count> (input, e.g. READ_IN 0 37)"
