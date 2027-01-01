from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from openicm.drivers.base import AlarmItem, InverterDriver, InverterTelemetry, SystemTelemetry
from openicm.drivers.modbus_rtu import ModbusRTUPort, to_s16
from openicm.drivers.models import get_model_spec
from openicm.drivers.usb_manager import list_candidate_ports, reset_usb_device_by_port

logger = logging.getLogger("openicm.driver.deye")

DEYE_RUN_STATE_MAP = {
    0: ("S", "Standby"),
    1: ("P", "Self-Check"),
    2: ("L", "Normal"),
    3: ("W", "Alarm"),
    4: ("F", "Fault"),
}


def decode_deye_serial(regs: List[int]) -> str:
    """Decode Deye/SunSynk/Sol-Ark 5-register ASCII serial number (regs 3..7)."""
    raw = bytearray()
    for r in regs[:5]:
        raw.append((r >> 8) & 0xFF)
        raw.append(r & 0xFF)
    return raw.decode("ascii", errors="ignore").strip("\x00 ").strip()


def decode_deye_live_block(
    regs_batt: List[int],
    regs_power: List[int],
    regs_grid: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """
    Decode standard Deye / SunSynk / Sol-Ark 1-Phase Hybrid holding registers:
      - regs_batt  (182..191): 182=batt_temp(0.1C - 100), 183=batt_v(0.01V), 184=soc(%),
                               186=pv1_w, 187=pv2_w, 190=batt_w(signed), 191=batt_a(0.01A signed)
      - regs_power (166..179): 166=grid_v(0.1V), 169=grid_w(signed), 175=inv_w, 178=load_w, 179=grid_hz(0.01Hz)
    """
    batt_temp = round((regs_batt[0] - 1000) / 10.0, 1) if len(regs_batt) > 0 and regs_batt[0] > 0 else 0.0
    batt_v = round(regs_batt[1] / 100.0, 2) if len(regs_batt) > 1 else 0.0
    batt_soc = float(regs_batt[2]) if len(regs_batt) > 2 else 0.0
    pv1_w = float(regs_batt[4]) if len(regs_batt) > 4 else 0.0
    pv2_w = float(regs_batt[5]) if len(regs_batt) > 5 else 0.0
    # Deye sign convention: positive batt_w = discharging; OpenICM uses positive = charging
    batt_w_raw = to_s16(regs_batt[8]) if len(regs_batt) > 8 else 0
    batt_a_raw = to_s16(regs_batt[9]) / 100.0 if len(regs_batt) > 9 else 0.0
    batt_net_a = round(-batt_a_raw, 2)

    grid_v = round(regs_power[0] / 10.0, 1) if len(regs_power) > 0 else 0.0
    grid_w = float(to_s16(regs_power[3])) if len(regs_power) > 3 else 0.0
    load_w = float(max(0, to_s16(regs_power[12]))) if len(regs_power) > 12 else 0.0
    grid_hz = round(regs_power[13] / 100.0, 2) if len(regs_power) > 13 and regs_power[13] > 0 else 50.0
    ac_out_v = round(regs_grid[0] / 10.0, 1) if (regs_grid and len(regs_grid) > 0 and regs_grid[0] > 0) else grid_v

    return {
        "battery_voltage": batt_v,
        "battery_soc": max(0.0, min(100.0, batt_soc)),
        "battery_charge_amps": max(0.0, batt_net_a),
        "battery_discharge_amps": max(0.0, -batt_net_a),
        "battery_watts": float(-batt_w_raw),
        "pv1_watts": pv1_w,
        "pv2_watts": pv2_w,
        "grid_voltage": grid_v,
        "grid_frequency": grid_hz,
        "grid_watts": grid_w,
        "ac_output_voltage": ac_out_v,
        "ac_output_frequency": grid_hz,
        "ac_output_active_w": load_w,
        "heatsink_temp_c": max(0.0, batt_temp),
    }


class DeyeModbusDriver(InverterDriver):
    """Deye / SunSynk / Sol-Ark Modbus RTU over RS485/USB-Serial driver (Beta)."""

    driver_name = "deye_modbus"

    def __init__(self, hardware_cfg: Dict[str, Any]):
        self.hardware_cfg = hardware_cfg
        self.units: List[Dict[str, Any]] = []
        for idx, cfg in enumerate(hardware_cfg.get("inverters", [])):
            spec = get_model_spec(cfg.get("model") or hardware_cfg.get("model"))
            self.units.append({
                "id": int(cfg.get("id", idx + 1)),
                "name": str(cfg.get("name", f"Deye {idx + 1}")),
                "role": str(cfg.get("role", "main")),
                "group_name": str(cfg.get("group_name", "Main Bank")),
                "pinned_serial": str(cfg.get("serial_number", "")).strip(),
                "serial_number": str(cfg.get("serial_number", "")).strip(),
                "rated_ac_w": int(cfg.get("rated_ac_w") or spec.get("rated_ac_w", 8000)),
                "max_pv_w": int(cfg.get("max_pv_w") or spec.get("max_pv_w", 10400)),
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
                logger.warning("Deye %s open failed: %s", u["name"], exc)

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
                regs = bus.read_registers(3, 5, func_code=0x03, timeout=1.2)
                if not regs:
                    time.sleep(0.25)
                    regs = bus.read_registers(3, 5, func_code=0x03, timeout=1.2)
                if regs:
                    sn = decode_deye_serial(regs)
                    if len(sn) >= 6 and sn not in seen:
                        seen.add(sn)
                        found.append({
                            "serial_number": sn,
                            "port": port,
                            "transport": "serial",
                            "guessed_model": "deye_sun_8k_sg01",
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
            model="Deye / SunSynk Hybrid (Modbus)",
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
                sn_regs = bus.read_registers(3, 5, func_code=0x03, timeout=1.2)
                if sn_regs:
                    u["serial_number"] = decode_deye_serial(sn_regs)
                    tel.serial_number = u["serial_number"]

            regs_batt = bus.read_registers(182, 10, func_code=0x03, timeout=1.5)
            regs_power = bus.read_registers(166, 14, func_code=0x03, timeout=1.5)
            if not regs_batt or not regs_power:
                u["consecutive_failures"] += 1
                tel.consecutive_failures = u["consecutive_failures"]
                tel.last_error = "Deye Modbus read timeout"
                return tel

            regs_state = bus.read_registers(59, 1, func_code=0x03, timeout=1.0)
            regs_ac_out = bus.read_registers(157, 1, func_code=0x03, timeout=1.0)
            regs_temp = bus.read_registers(90, 2, func_code=0x03, timeout=1.0)

            d = decode_deye_live_block(regs_batt, regs_power, regs_ac_out)
            u["consecutive_failures"] = 0
            tel.connected = True
            tel.battery_voltage = d["battery_voltage"]
            tel.battery_soc = d["battery_soc"]
            tel.battery_charge_amps = d["battery_charge_amps"]
            tel.battery_discharge_amps = d["battery_discharge_amps"]
            tel.pv1_watts = d["pv1_watts"]
            tel.pv2_watts = d["pv2_watts"]
            tel.grid_voltage = d["grid_voltage"]
            tel.grid_frequency = d["grid_frequency"]
            tel.grid_watts = d["grid_watts"]
            tel.ac_output_voltage = d["ac_output_voltage"]
            tel.ac_output_frequency = d["ac_output_frequency"]
            tel.ac_output_active_w = d["ac_output_active_w"]
            tel.ac_output_apparent_va = d["ac_output_active_w"]
            tel.load_percent = round((tel.ac_output_active_w / max(1, tel.rated_ac_w)) * 100.0, 1)
            if regs_temp and len(regs_temp) >= 2 and regs_temp[1] > 1000:
                tel.heatsink_temp_c = round((regs_temp[1] - 1000) / 10.0, 1)
            else:
                tel.heatsink_temp_c = d["heatsink_temp_c"]

            st_code = regs_state[0] if regs_state else 2
            mc, ml = DEYE_RUN_STATE_MAP.get(st_code, ("L", "Normal"))
            tel.work_mode_code = mc
            tel.work_mode = "Battery" if (ml == "Normal" and tel.grid_watts < 50) else ml
            tel.parallel_role = "Single" if len(self.units) <= 1 else "Parallel"
            tel.settings_synced = True
            return tel
        except Exception as exc:
            u["consecutive_failures"] += 1
            tel.consecutive_failures = u["consecutive_failures"]
            tel.last_error = f"Deye Modbus error: {exc}"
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
        # Reg 243: Energy pattern (0=Battery First, 1=Load First); Reg 248: Time-of-use enable
        val = 0 if mode.upper() in ("GRID", "UTI") else 1
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(243, val):
                ok_all = False
        return ok_all, f"Deye energy pattern set ({mode})"

    def set_charger_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        # Reg 232: Grid Charge Enable (0=Disabled, 1=Enabled)
        val = 1 if mode.upper() in ("UTILITY_AND_SOLAR", "UTILITY_FIRST", "SNU", "CSO") else 0
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(232, val):
                ok_all = False
        return ok_all, f"Deye grid charge {'enabled' if val else 'disabled'}"

    def set_max_ac_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        # Reg 230: Max Grid Charge Current (A)
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(230, max(0, min(185, int(amps)))):
                ok_all = False
        return ok_all, f"Deye max AC charge current set to {amps}A"

    def set_max_total_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        # Reg 210: Max Battery Charge Current (A)
        ok_all = True
        for u in self._targets(inverter_id, role):
            if not u["bus"].write_register(210, max(0, min(185, int(amps)))):
                ok_all = False
        return ok_all, f"Deye max total charge current set to {amps}A"

    def set_voltages(
        self,
        bulk_v: Optional[float] = None,
        float_v: Optional[float] = None,
        back_to_grid_v: Optional[float] = None,
        back_to_discharge_v: Optional[float] = None,
        inverter_id: Optional[int] = None,
    ) -> Tuple[bool, str]:
        # Reg 202: Absorption/Bulk (0.01V), Reg 201: Float (0.01V), Reg 218: Low Batt/Grid (0.01V)
        ok_all = True
        for u in self._targets(inverter_id):
            if bulk_v is not None and not u["bus"].write_register(202, int(round(bulk_v * 100))):
                ok_all = False
            if float_v is not None and not u["bus"].write_register(201, int(round(float_v * 100))):
                ok_all = False
            if back_to_grid_v is not None and not u["bus"].write_register(218, int(round(back_to_grid_v * 100))):
                ok_all = False
        return ok_all, "Deye battery voltages updated"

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
        Read Deye/SunSynk/Sol-Ark Modbus registers via:
          - READ <addr> <count>    (Holding registers, FC 0x03 — e.g. READ 182 10)
          - READ_IN <addr> <count> (Input registers, FC 0x04)
          - Legacy R:<addr>:<count>
        """
        raw = cmd.strip().upper()
        target = next((u for u in self.units if u["id"] == inverter_id), self.units[0] if self.units else None)
        if not target:
            return False, "No Deye inverter configured"
        tokens = [t for t in raw.replace(":", " ").split() if t]
        if len(tokens) >= 2 and tokens[0] in ("READ", "READ_IN", "R", "H", "I"):
            try:
                addr = int(tokens[1])
                cnt = int(tokens[2]) if len(tokens) > 2 else 1
            except ValueError:
                return False, "Invalid register address or count (example: READ 182 10)"
            cnt = max(1, min(64, cnt))
            fc = 0x04 if tokens[0] in ("READ_IN", "I") else 0x03
            regs = target["bus"].read_registers(addr, cnt, func_code=fc)
            if regs is None:
                return False, f"Modbus timeout reading FC0{fc} reg {addr} (count {cnt})"
            end_addr = addr + len(regs) - 1
            return True, f"Reg {addr}..{end_addr} (FC0{fc}): {regs}"
        return False, "Use READ <addr> <count> (e.g. READ 182 10) or READ_IN <addr> <count>"
