from __future__ import annotations

import math
import random
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from openicm.drivers.base import AlarmItem, InverterDriver, InverterTelemetry, SystemTelemetry


class SimulatorDriver(InverterDriver):
    """Realistic 1-to-9 parallel Axpert MKS2-11000 simulator for Windows/dev testing."""

    driver_name = "simulator"

    def __init__(self, hardware_cfg: Optional[Dict[str, Any]] = None):
        self.hardware_cfg = hardware_cfg or {}
        inv_cfgs = self.hardware_cfg.get("inverters") or [
            {"id": 1, "name": "Inverter 1 (MKS2-11000)"},
            {"id": 2, "name": "Inverter 2 (MKS2-11000)"},
        ]
        self.inv_defs: List[Tuple[int, str, str, str, str]] = [
            (
                int(c.get("id", idx + 1)),
                str(c.get("name") or f"Inverter {idx + 1} (MKS2-11000)"),
                str(c.get("port") or f"/dev/ttyUSB{idx}"),
                str(c.get("serial_number") or ""),
                str(c.get("role") or "main").lower(),
            )
            for idx, c in enumerate(inv_cfgs)
        ]
        self.soc = 74.0
        # Per-inverter settings so individual inverter tuning can be tested cleanly
        self._per_inv: Dict[int, Dict[str, Any]] = {}
        for inv_id, _, _, _, role in self.inv_defs:
            self._per_inv[inv_id] = {
                "output_priority": "GRID" if role == "charger_only" else "SBU",
                "charger_priority": "SOLAR_ONLY",
                "max_ac_charge_amps": 80 if role == "charger_only" else 60,
                "max_total_charge_amps": 100,
                "bulk_voltage": 55.2,
                "float_voltage": 54.0,
                "back_to_grid_voltage": 48.0,
                "back_to_discharge_voltage": 53.0,
                "overload_restart": True,
                "overtemp_restart": True,
            }
        self._injected_alarms: Dict[int, List[AlarmItem]] = {inv_id: [] for inv_id, _, _, _, _ in self.inv_defs}
        self._tick = 0

    def connect(self) -> None:
        pass

    def disconnect(self) -> None:
        pass

    def inject_alarm(self, inverter_id: int, code: str, severity: str, description: str) -> None:
        alarms = self._injected_alarms.setdefault(inverter_id, [])
        if not any(a.code == code for a in alarms):
            alarms.append(AlarmItem(code=code, severity=severity, description=description))

    def clear_alarms(self, inverter_id: Optional[int] = None) -> None:
        if inverter_id is None:
            for k in self._injected_alarms:
                self._injected_alarms[k] = []
        else:
            self._injected_alarms[inverter_id] = []

    def _targets(self, inverter_id: Optional[int], role: Optional[str] = None) -> List[int]:
        return [
            inv_id
            for inv_id, _, _, _, r in self.inv_defs
            if (inverter_id is None or inv_id == inverter_id) and (role is None or r == role)
        ]

    def poll(self) -> SystemTelemetry:
        self._tick += 1
        now = datetime.now()
        hour_frac = now.hour + now.minute / 60.0
        main_defs = [d for d in self.inv_defs if d[4] != "charger_only"]
        n_main = max(1, len(main_defs))
        n_inv = max(1, len(self.inv_defs))

        # Scale simulated solar & load realistically with number of main load-bearing inverters
        if 7.0 <= hour_frac <= 18.0:
            solar_factor = math.sin(math.pi * (hour_frac - 7.0) / 11.0)
            total_pv = max(0.0, (2600.0 * n_main) * solar_factor + random.uniform(-120, 120))
        else:
            total_pv = 0.0

        base_load = (925.0 * n_main) + (350.0 * n_main) * math.sin(self._tick / 12.0) + random.uniform(-120, 120)
        total_load = max(400.0, base_load)

        batt_v = round(48.0 + (self.soc / 100.0) * 6.8, 2)
        first_main_id = main_defs[0][0] if main_defs else self.inv_defs[0][0]
        first_cfg = self._per_inv[first_main_id]
        in_grid_mode = first_cfg["output_priority"] in ("GRID", "UTILITY")
        ac_charging = in_grid_mode and first_cfg["charger_priority"] in ("UTILITY_FIRST", "UTILITY_AND_SOLAR") and self.soc < 99.5

        if in_grid_mode:
            work_mode = "Line (Grid)"
            work_code = "L"
            if ac_charging:
                target_chg_w = min(first_cfg["max_ac_charge_amps"] * n_main * batt_v, 3250.0 * n_main)
                main_batt_w = target_chg_w
            else:
                main_batt_w = max(0.0, total_pv)
            main_grid_w = max(0.0, total_load + main_batt_w - total_pv)
        else:
            work_mode = "Battery"
            work_code = "B"
            main_grid_w = 0.0
            main_batt_w = total_pv - total_load

        invs: List[InverterTelemetry] = []
        all_alarms: List[Dict[str, Any]] = []
        total_charger_only_w = 0.0
        main_idx = 0

        for idx, (inv_id, name, port, pinned_sn, inv_role) in enumerate(self.inv_defs):
            cfg = self._per_inv[inv_id]
            inv_alarms = list(self._injected_alarms.get(inv_id, []))
            has_fault = any(a.severity == "fault" for a in inv_alarms)
            for a in inv_alarms:
                all_alarms.append(
                    {
                        "inverter_id": inv_id,
                        "inverter_name": name,
                        "code": a.code,
                        "severity": a.severity,
                        "description": a.description,
                    }
                )

            if inv_role == "charger_only":
                # Dedicated standalone 3-phase battery charger: 0W AC output load, pumps grid AC into battery when enabled
                chg_active = cfg["charger_priority"] in ("UTILITY_FIRST", "UTILITY_AND_SOLAR") and self.soc < 99.5
                inv_load = 0.0
                inv_pv1 = 0.0
                inv_pv2 = 0.0
                inv_batt_w = round(cfg["max_ac_charge_amps"] * batt_v * 0.85, 1) if chg_active else 0.0
                inv_grid = inv_batt_w
                total_charger_only_w += inv_batt_w
                chg_a = round(inv_batt_w / batt_v, 1) if inv_batt_w > 0 else 0.0
                dis_a = 0.0
                u_work_mode = "Fault" if has_fault else ("Line (Charging)" if chg_active else "Standby (Charger)")
                u_work_code = "F" if has_fault else ("L" if chg_active else "S")
                p_role = f"Standalone Charger (Phase L{(idx % 3) + 1})"
                g_name = "3-Phase Chargers"
            else:
                jitter = 1.0 + ((main_idx % 3) - 1) * 0.025
                ratio = jitter / n_main
                inv_load = round(total_load * ratio, 1)
                inv_pv1 = round(total_pv * ratio * 0.58, 1)
                inv_pv2 = round(total_pv * ratio * 0.42, 1)
                inv_grid = round(main_grid_w * ratio, 1)
                inv_batt_w = main_batt_w * ratio
                chg_a = round(max(0.0, inv_batt_w / batt_v), 1)
                dis_a = round(max(0.0, -inv_batt_w / batt_v), 1)
                u_work_mode = "Fault" if has_fault else work_mode
                u_work_code = "F" if has_fault else work_code
                if inv_role == "standalone":
                    p_role = "Single"
                    g_name = "Standalone"
                else:
                    p_role = "Single" if n_main == 1 else ("Parallel HS" if main_idx == 0 else "Parallel SL")
                    g_name = "Main Bank"
                main_idx += 1

            invs.append(
                InverterTelemetry(
                    inverter_id=inv_id,
                    name=name,
                    connected=True,
                    active_port=port,
                    pinned_serial=pinned_sn or f"96342207600{390 + inv_id}",
                    serial_number=pinned_sn or f"96342207600{390 + inv_id}",
                    firmware_main="VERFW:00064.03",
                    firmware_panel="VERFW:00038.04",
                    model="MKS2-11000 (Simulated)",
                    role=inv_role,
                    group_name=g_name,
                    parallel_role=p_role,
                    fault_code=inv_alarms[0].code if has_fault else "00",
                    work_mode=u_work_mode,
                    work_mode_code=u_work_code,
                    output_priority=cfg["output_priority"],
                    charger_priority=cfg["charger_priority"],
                    grid_voltage=round(241.5 + random.uniform(-1.0, 1.0), 1),
                    grid_frequency=round(50.0 + random.uniform(-0.04, 0.04), 2),
                    ac_output_voltage=round(239.8 + random.uniform(-0.3, 0.3), 1) if inv_role != "charger_only" else 0.0,
                    ac_output_frequency=50.0 if inv_role != "charger_only" else 0.0,
                    ac_output_apparent_va=round(inv_load * 1.06, 1),
                    ac_output_active_w=inv_load,
                    load_percent=round(inv_load / 11000.0 * 100.0, 1),
                    bus_voltage=round(384.0 + idx * 0.7, 1),
                    battery_voltage=batt_v,
                    scc_battery_voltage=round(batt_v + 0.08, 2),
                    battery_charge_amps=chg_a,
                    battery_discharge_amps=dis_a,
                    battery_soc=round(self.soc, 1),
                    heatsink_temp_c=round(36.0 + idx * 0.6 + ((inv_load + inv_grid * 0.5) / 11000.0) * 18.0, 1),
                    pv1_voltage=round(318.0 + idx * 2.1, 1) if inv_pv1 > 10 else 0.0,
                    pv1_current=round(inv_pv1 / 320.0, 1) if inv_pv1 > 10 else 0.0,
                    pv1_watts=inv_pv1,
                    pv2_voltage=round(308.0 + idx * 1.7, 1) if inv_pv2 > 10 else 0.0,
                    pv2_current=round(inv_pv2 / 310.0, 1) if inv_pv2 > 10 else 0.0,
                    pv2_watts=inv_pv2,
                    grid_watts=inv_grid,
                    max_ac_charge_amps=cfg["max_ac_charge_amps"],
                    max_total_charge_amps=cfg["max_total_charge_amps"],
                    bulk_voltage=cfg["bulk_voltage"],
                    float_voltage=cfg["float_voltage"],
                    back_to_grid_voltage=cfg["back_to_grid_voltage"],
                    back_to_discharge_voltage=cfg["back_to_discharge_voltage"],
                    overload_restart_enabled=cfg["overload_restart"],
                    overtemp_restart_enabled=cfg["overtemp_restart"],
                    settings_synced=True,
                    supported_ac_charge_amps=[2, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150],
                    supported_total_charge_amps=[10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150],
                    consecutive_failures=0,
                    alarms=inv_alarms,
                )
            )

        total_batt_w = main_batt_w + total_charger_only_w
        batt_capacity_wh = 725.0 * 48.0 * (n_inv / 2.0)
        delta_soc = (total_batt_w * (3.0 / 3600.0)) / max(1000.0, batt_capacity_wh) * 100.0
        self.soc = max(12.0, min(100.0, self.soc + delta_soc))

        return SystemTelemetry(
            timestamp=now.strftime("%Y-%m-%d %H:%M:%S"),
            driver=self.driver_name,
            inverters=invs,
            total_grid_w=round(sum(i.grid_watts for i in invs), 1),
            total_load_w=round(sum(i.ac_output_active_w for i in invs), 1),
            total_pv_w=round(sum(i.total_pv_watts for i in invs), 1),
            total_battery_w=round(sum(i.battery_watts for i in invs), 1),
            battery_voltage=batt_v,
            battery_amps=round(sum(i.battery_net_amps for i in invs), 2),
            battery_soc=round(self.soc, 1),
            grid_voltage=invs[0].grid_voltage,
            grid_frequency=invs[0].grid_frequency,
            max_temp_c=max(i.heatsink_temp_c for i in invs),
            system_mode=invs[0].work_mode,
            active_alarms=all_alarms,
        )

    def set_output_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = mode.upper()
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["output_priority"] = val
        return True, f"Simulated output priority set to {val}"

    def set_charger_priority(self, mode: str, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = mode.upper()
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["charger_priority"] = val
        return True, f"Simulated charger priority set to {val}"

    def set_max_ac_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = max(2, min(150, int(amps)))
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["max_ac_charge_amps"] = val
        return True, f"Simulated max AC charge set to {val}A"

    def set_max_total_charge_amps(self, amps: int, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = max(10, min(200, int(amps)))
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["max_total_charge_amps"] = val
        return True, f"Simulated max total charge set to {val}A"

    def set_bulk_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = round(float(volts), 1)
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["bulk_voltage"] = val
        return True, f"Simulated bulk voltage set to {val}V"

    def set_float_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = round(float(volts), 1)
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["float_voltage"] = val
        return True, f"Simulated float voltage set to {val}V"

    def set_back_to_grid_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = round(float(volts), 1)
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["back_to_grid_voltage"] = val
        return True, f"Simulated back-to-grid voltage set to {val}V"

    def set_back_to_discharge_voltage(self, volts: float, inverter_id: Optional[int] = None, role: Optional[str] = None) -> Tuple[bool, str]:
        val = round(float(volts), 1)
        for tid in self._targets(inverter_id, role):
            self._per_inv[tid]["back_to_discharge_voltage"] = val
        return True, f"Simulated back-to-discharge voltage set to {val}V"

    def set_auto_restart(
        self,
        overload_restart: Optional[bool] = None,
        overtemp_restart: Optional[bool] = None,
        inverter_id: Optional[int] = None,
        role: Optional[str] = None,
    ) -> Tuple[bool, str]:
        for tid in self._targets(inverter_id, role):
            if overload_restart is not None:
                self._per_inv[tid]["overload_restart"] = bool(overload_restart)
            if overtemp_restart is not None:
                self._per_inv[tid]["overtemp_restart"] = bool(overtemp_restart)
        return True, "Simulated auto-restart flags updated"

    def discover_inverters(self) -> List[Dict[str, Any]]:
        return [
            {
                "serial_number": pinned_sn or f"96342207600{390 + inv_id}",
                "port": port,
                "transport": "serial",
            }
            for inv_id, _, port, pinned_sn, _ in self.inv_defs
        ]

    def recover_inverter(self, inverter_id: Optional[int] = None) -> Tuple[bool, str]:
        return True, f"Simulated USB reset & serial re-bind complete for {'all inverters' if inverter_id is None else f'Inverter {inverter_id}'}"

    def send_raw_command(self, cmd: str, inverter_id: int = 1) -> Tuple[bool, str]:
        c = cmd.strip().upper()
        if c == "QID":
            return True, f"96342207600{390 + inverter_id}"
        if c == "QVFW":
            return True, "VERFW:00064.03"
        if c == "QVFW3":
            return True, "VERFW:00038.04"
        if c == "QMOD":
            return True, "B" if self._per_inv.get(inverter_id, {}).get("output_priority") != "GRID" else "L"
        if c == "QPIWS":
            return True, "0" * 36
        if c == "QPIGS":
            return True, f"241.5 50.0 239.8 50.0 01100 01020 009 385 53.10 000 {int(self.soc):03d} 0042 00.0 000.0 53.10 00019 00010000 00 00 00000 010"
        if c == "QPIGS2":
            return True, "00.0 000.0 00000"
        if c == "QPIRI":
            return True, "230.0 47.8 230.0 50.0 47.8 11000 11000 48.0 48.0 44.0 55.2 54.0 2 060 100 0 2 3 9 01 0 0 53.0 0 1"
        return True, f"ACK (simulated {c} on Inv {inverter_id})"
