from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple

BATTERY_CHEMISTRIES: Dict[str, Dict[str, Any]] = {
    "lifepo4": {
        "label": "LiFePO4",
        "charge_efficiency": 0.98,
        "full_v_48": 55.2,
        "empty_v_48": 47.6,
    },
    "nmc": {
        "label": "NMC",
        "charge_efficiency": 0.985,
        "full_v_48": 57.4,
        "empty_v_48": 46.2,
    },
    "lead_acid": {
        "label": "Lead-Acid / AGM",
        "charge_efficiency": 0.88,
        "full_v_48": 56.4,
        "empty_v_48": 46.8,
    },
}


def get_chemistry_profile(key: Optional[str]) -> Dict[str, Any]:
    return BATTERY_CHEMISTRIES.get(str(key or "lifepo4").lower(), BATTERY_CHEMISTRIES["lifepo4"])


def _estimate_soc_from_voltage(
    voltage: float,
    nominal_v: float = 48.0,
    min_v_seen: Optional[float] = None,
    max_v_seen: Optional[float] = None,
) -> float:
    """Rough voltage-to-SOC curve (48V LiFePO4/lead-acid default, scaled for 12V/24V)."""
    if voltage <= 1.0:
        return 0.0
    scale = max(1.0, round(nominal_v / 12.0)) / 4.0  # 1.0 for 48V, 0.5 for 24V, 0.25 for 12V
    v_norm = voltage / scale
    # If auto-hybrid has seen a real wide voltage swing (>= 4.5V on 48V), blend it into the bounds
    low_v = 47.2
    high_v = 55.2
    if min_v_seen is not None and max_v_seen is not None:
        span = (max_v_seen - min_v_seen) / scale
        if span >= 4.5:
            low_v = max(44.0, min(50.5, min_v_seen / scale))
            high_v = max(53.0, min(58.0, max_v_seen / scale))
    if high_v <= low_v:
        return 50.0
    pct = ((v_norm - low_v) / (high_v - low_v)) * 100.0
    return round(max(0.0, min(100.0, pct)), 1)


class BatterySocTracker:
    """
    Computes system Battery SOC according to the user's selected method:
      - 'voltage' : Battery Percentage Calculated by Voltage (wildly inaccurate)
      - 'coulomb' : Battery Calculated by Capacity Used (Ah Coulomb counter + optional Auto/Hybrid learning)
      - 'rs485'   : RS485 Communications with the Actual BMS (recommended)
    """

    def __init__(self) -> None:
        self._last_mono: float = 0.0
        self._last_persist_mono: float = 0.0
        self._remaining_ah: Optional[float] = None
        self._learned_capacity_ah: float = 0.0
        self._cycle_ah_discharged: float = 0.0
        self._cycle_ah_charged: float = 0.0
        self._saw_full_anchor: bool = False
        self._saw_empty_anchor: bool = False
        self._min_v_seen: Optional[float] = None
        self._max_v_seen: Optional[float] = None
        self._min_a_seen: Optional[float] = None
        self._max_a_seen: Optional[float] = None
        self._loaded_from_settings: bool = False
        self._last_source_label: str = "Initializing"
        self._anchor_full_v: Optional[float] = None
        self._anchor_empty_v: Optional[float] = None
        self._last_bms_soc: Optional[float] = None
        self._last_bms_cap_ah: float = 0.0
        self._last_bms_mono: float = 0.0

    def load_from_settings(self, settings: Dict[str, Any]) -> None:
        bms_cfg = settings.get("bms", {})
        if not self._loaded_from_settings:
            rem = bms_cfg.get("coulomb_remaining_ah")
            self._remaining_ah = float(rem) if rem is not None else None
            self._learned_capacity_ah = float(bms_cfg.get("coulomb_learned_capacity_ah") or 0.0)
            self._cycle_ah_discharged = float(bms_cfg.get("coulomb_cycle_ah_discharged") or 0.0)
            self._cycle_ah_charged = float(bms_cfg.get("coulomb_cycle_ah_charged") or 0.0)
            self._min_v_seen = float(bms_cfg["coulomb_min_v_seen"]) if bms_cfg.get("coulomb_min_v_seen") is not None else None
            self._max_v_seen = float(bms_cfg["coulomb_max_v_seen"]) if bms_cfg.get("coulomb_max_v_seen") is not None else None
            self._min_a_seen = float(bms_cfg["coulomb_min_a_seen"]) if bms_cfg.get("coulomb_min_a_seen") is not None else None
            self._max_a_seen = float(bms_cfg["coulomb_max_a_seen"]) if bms_cfg.get("coulomb_max_a_seen") is not None else None
            self._loaded_from_settings = True

    def effective_capacity_ah(self, settings: Dict[str, Any]) -> Tuple[float, bool]:
        """Returns (capacity_ah, is_estimated). When Auto/Hybrid is enabled, learned usable Ah takes priority over Day-1 manufacturer guide."""
        bms_cfg = settings.get("bms", {})
        auto_hybrid = bool(bms_cfg.get("coulomb_auto_hybrid", True))
        user_ah = float(bms_cfg.get("coulomb_capacity_ah") or 0.0)
        if auto_hybrid and self._learned_capacity_ah >= 20.0:
            return self._learned_capacity_ah, True
        if user_ah > 0:
            return user_ah, False
        if self._learned_capacity_ah >= 20.0:
            return self._learned_capacity_ah, True
        sys_ah = float(settings.get("system", {}).get("battery_capacity_ah") or 0.0)
        if sys_ah > 0:
            return sys_ah, True
        return 200.0, True

    def calibrate(self, soc_pct: float, settings: Dict[str, Any]) -> Dict[str, Any]:
        """Anchor the Coulomb counter immediately to a known SOC percentage (e.g. 100% when full)."""
        self.load_from_settings(settings)
        pct = max(0.0, min(100.0, float(soc_pct)))
        cap_ah, _ = self.effective_capacity_ah(settings)
        self._remaining_ah = round(cap_ah * (pct / 100.0), 2)
        if pct >= 99.0:
            self._cycle_ah_discharged = 0.0
            self._cycle_ah_charged = 0.0
        return self.persistence_patch()

    def update(
        self,
        settings: Dict[str, Any],
        battery_voltage: float,
        battery_amps: float,
        inverter_soc: float,
        bms_bank: Optional[Dict[str, Any]],
        now_mono: Optional[float] = None,
        back_to_battery_v: Optional[float] = None,
        back_to_grid_v: Optional[float] = None,
    ) -> Tuple[float, Optional[Dict[str, Any]]]:
        """
        Update tracker with latest poll sample and return (computed_soc_pct, optional_db_patch_for_bms_settings).
        """
        self.load_from_settings(settings)
        now = time.monotonic() if now_mono is None else now_mono
        dt = (now - self._last_mono) if self._last_mono > 0 else 0.0
        # Guard against huge jumps after sleep/clock pause
        dt = max(0.0, min(dt, 300.0))
        self._last_mono = now

        bms_cfg = settings.get("bms", {})
        sys_cfg = settings.get("system", {})
        mode = str(bms_cfg.get("soc_mode") or "coulomb").lower()
        nominal_v = float(sys_cfg.get("battery_nominal_v") or 48.0)
        auto_hybrid = bool(bms_cfg.get("coulomb_auto_hybrid", True))
        chem_key = str(bms_cfg.get("coulomb_chemistry") or "lifepo4").lower()
        chem = get_chemistry_profile(chem_key)
        charge_eff = float(bms_cfg.get("coulomb_charge_efficiency") or chem["charge_efficiency"])
        # If user hasn't explicitly overridden charge_efficiency, follow the selected chemistry profile
        if "coulomb_chemistry" in bms_cfg and bms_cfg.get("coulomb_charge_efficiency") in (None, 0.96):
            charge_eff = float(chem["charge_efficiency"])
        user_ah = float(bms_cfg.get("coulomb_capacity_ah") or 0.0)

        # Always track observed min/max voltage and current (when valid) so switching to Auto/Hybrid has instant history
        if battery_voltage > 5.0:
            if self._min_v_seen is None or battery_voltage < self._min_v_seen:
                self._min_v_seen = round(battery_voltage, 2)
            if self._max_v_seen is None or battery_voltage > self._max_v_seen:
                self._max_v_seen = round(battery_voltage, 2)
        if abs(battery_amps) < 1000.0:
            if self._min_a_seen is None or battery_amps < self._min_a_seen:
                self._min_a_seen = round(battery_amps, 2)
            if self._max_a_seen is None or battery_amps > self._max_a_seen:
                self._max_a_seen = round(battery_amps, 2)

        # Always integrate Coulomb counter in the background so it's warm even if user toggles modes
        cap_ah, is_estimated = self.effective_capacity_ah(settings)
        if self._remaining_ah is None:
            # Seed starting Ah from voltage curve (or inverter SOC if sensible)
            seed_soc = (
                inverter_soc
                if inverter_soc > 0
                else _estimate_soc_from_voltage(battery_voltage, nominal_v, self._min_v_seen, self._max_v_seen)
            )
            self._remaining_ah = round(cap_ah * (max(0.0, min(100.0, seed_soc)) / 100.0), 3)

        if dt > 0.0 and abs(battery_amps) > 0.05:
            delta_ah = battery_amps * (dt / 3600.0)
            if delta_ah > 0:
                eff_in = delta_ah * charge_eff
                self._remaining_ah += eff_in
                self._cycle_ah_charged += eff_in
            else:
                self._remaining_ah += delta_ah
                self._cycle_ah_discharged += abs(delta_ah)

        # Auto / Hybrid calibration & capacity learning using real inverter Back-to-Battery & Back-to-Grid voltages
        if auto_hybrid and battery_voltage > 5.0:
            scale = max(1.0, round(nominal_v / 12.0)) / 4.0
            v_norm = battery_voltage / scale
            if back_to_battery_v is not None and back_to_battery_v > 5.0:
                full_v = (float(back_to_battery_v) / scale) - 0.1
                self._anchor_full_v = round(float(back_to_battery_v), 1)
            else:
                full_v = float(chem["full_v_48"])
                self._anchor_full_v = round(full_v * scale, 1)

            if back_to_grid_v is not None and back_to_grid_v > 5.0:
                empty_v = (float(back_to_grid_v) / scale) + 0.1
                self._anchor_empty_v = round(float(back_to_grid_v), 1)
            else:
                empty_v = float(chem["empty_v_48"])
                self._anchor_empty_v = round(empty_v * scale, 1)

            # Full-charge anchor: reached user's Back-to-Battery top voltage + tapering/idle charge current
            if v_norm >= full_v and 0.0 <= battery_amps <= max(5.0, cap_ah * 0.03):
                # Only learn capacity on a genuine Empty -> Full swing so partial multi-day cycles never stack up!
                if self._saw_empty_anchor and self._cycle_ah_charged >= 30.0:
                    self._learned_capacity_ah = round(
                        (self._learned_capacity_ah * 0.5 + self._cycle_ah_charged * 0.5)
                        if self._learned_capacity_ah >= 20.0
                        else self._cycle_ah_charged,
                        1,
                    )
                    cap_ah, is_estimated = self.effective_capacity_ah(settings)
                self._remaining_ah = cap_ah
                self._cycle_ah_discharged = 0.0
                self._cycle_ah_charged = 0.0
                self._saw_empty_anchor = False
                self._saw_full_anchor = True
            # Bottom-end anchor: reached user's Back-to-Grid voltage while discharging
            elif v_norm <= empty_v and battery_amps <= 0.0:
                # Only learn capacity on a genuine Full -> Empty swing (or first-ever deep discharge)
                if (self._saw_full_anchor or self._learned_capacity_ah < 20.0) and self._cycle_ah_discharged >= 30.0:
                    est_cap = self._cycle_ah_discharged
                    self._learned_capacity_ah = round(
                        (self._learned_capacity_ah * 0.5 + est_cap * 0.5)
                        if self._learned_capacity_ah >= 20.0
                        else est_cap,
                        1,
                    )
                    cap_ah, is_estimated = self.effective_capacity_ah(settings)
                self._remaining_ah = min(self._remaining_ah, cap_ah * 0.05)
                self._cycle_ah_charged = 0.0
                self._cycle_ah_discharged = 0.0
                self._saw_full_anchor = False
                self._saw_empty_anchor = True

        self._remaining_ah = max(0.0, min(cap_ah, self._remaining_ah))
        coulomb_soc = round((self._remaining_ah / cap_ah) * 100.0, 1) if cap_ah > 0 else 0.0

        # Select final SOC according to user's chosen method
        bms_online = bool(bms_bank and bms_bank.get("connected_count", 0) > 0)
        if mode == "rs485":
            if bms_online:
                final_soc = round(float(bms_bank["weighted_soc"]), 1)
                self._last_bms_soc = final_soc
                self._last_bms_cap_ah = float(bms_bank.get("total_capacity_ah") or 0.0) or cap_ah
                self._last_bms_mono = now
                self._last_source_label = f"RS485 BMS ({bms_bank['connected_count']} pack(s) online)"
            elif self._last_bms_soc is not None and (now - self._last_bms_mono) <= 1800.0:
                # Smooth Coulomb hold during brief BLE/RS485 dropouts (up to 30m) so History SOC never spikes!
                hold_cap = max(20.0, self._last_bms_cap_ah or cap_ah)
                if dt > 0.0 and abs(battery_amps) > 0.05:
                    delta_soc = (battery_amps * (dt / 3600.0) / hold_cap) * 100.0
                    self._last_bms_soc = max(0.0, min(100.0, self._last_bms_soc + delta_soc))
                final_soc = round(self._last_bms_soc, 1)
                self._last_source_label = "BMS Reconnecting (Holding SOC via live Amps)"
            else:
                # Fallback gracefully if RS485 BMS has never connected or offline > 30 min
                final_soc = round(inverter_soc, 1) if inverter_soc > 0 else _estimate_soc_from_voltage(battery_voltage, nominal_v)
                self._last_source_label = "RS485 BMS (No BMS connected — showing inverter fallback)"
        elif mode == "coulomb":
            final_soc = coulomb_soc
            if user_ah <= 0 and self._learned_capacity_ah < 20.0:
                self._last_source_label = "Capacity Used (Waiting for full charge/discharge cycle — or enter Ah)"
            else:
                cap_tag = f"{cap_ah:.0f} Ah (Auto-Hybrid)" if is_estimated else f"{cap_ah:.0f} Ah"
                self._last_source_label = f"Capacity Used ({self._remaining_ah:.1f} / {cap_tag})"
        else:  # "voltage"
            final_soc = (
                round(inverter_soc, 1)
                if inverter_soc > 0
                else _estimate_soc_from_voltage(battery_voltage, nominal_v)
            )
            self._last_source_label = f"Inverter-Reported SOC ({battery_voltage:.2f} V)"

        patch: Optional[Dict[str, Any]] = None
        if now - self._last_persist_mono >= 60.0:
            self._last_persist_mono = now
            patch = self.persistence_patch()

        return final_soc, patch

    def persistence_patch(self) -> Dict[str, Any]:
        return {
            "coulomb_remaining_ah": round(self._remaining_ah, 2) if self._remaining_ah is not None else None,
            "coulomb_learned_capacity_ah": round(self._learned_capacity_ah, 1),
            "coulomb_cycle_ah_discharged": round(self._cycle_ah_discharged, 2),
            "coulomb_cycle_ah_charged": round(self._cycle_ah_charged, 2),
            "coulomb_min_v_seen": self._min_v_seen,
            "coulomb_max_v_seen": self._max_v_seen,
            "coulomb_min_a_seen": self._min_a_seen,
            "coulomb_max_a_seen": self._max_a_seen,
        }

    def get_status(self, settings: Dict[str, Any], bms_bank: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        self.load_from_settings(settings)
        bms_cfg = settings.get("bms", {})
        mode = str(bms_cfg.get("soc_mode") or "coulomb").lower()
        user_ah = float(bms_cfg.get("coulomb_capacity_ah") or 0.0)
        auto_hybrid = bool(bms_cfg.get("coulomb_auto_hybrid", True))
        cap_ah, is_estimated = self.effective_capacity_ah(settings)
        rem_ah = round(self._remaining_ah, 1) if self._remaining_ah is not None else 0.0
        waiting_for_cycle = mode == "coulomb" and user_ah <= 0 and self._learned_capacity_ah < 20.0
        is_learning = mode == "coulomb" and auto_hybrid and self._learned_capacity_ah < 20.0
        bms_online_cnt = int(bms_bank.get("connected_count", 0)) if bms_bank else 0
        bms_total_cnt = int(bms_bank.get("total_packs", 0)) if bms_bank else 0
        waiting_for_bms = (mode == "rs485") and (bms_total_cnt > 0) and (bms_online_cnt == 0)
        return {
            "mode": mode,
            "waiting_for_cycle": waiting_for_cycle,
            "waiting_for_bms": waiting_for_bms,
            "is_learning": is_learning,
            "source_label": self._last_source_label,
            "coulomb_chemistry": str(bms_cfg.get("coulomb_chemistry") or "lifepo4").lower(),
            "coulomb_capacity_ah": user_ah,
            "coulomb_auto_hybrid": auto_hybrid,
            "effective_capacity_ah": round(cap_ah, 1),
            "capacity_is_estimated": is_estimated,
            "remaining_ah": rem_ah,
            "coulomb_soc": round((rem_ah / cap_ah) * 100.0, 1) if cap_ah > 0 else 0.0,
            "learned_capacity_ah": round(self._learned_capacity_ah, 1),
            "anchor_full_v": self._anchor_full_v,
            "anchor_empty_v": self._anchor_empty_v,
            "min_v_seen": self._min_v_seen,
            "max_v_seen": self._max_v_seen,
            "min_a_seen": self._min_a_seen,
            "max_a_seen": self._max_a_seen,
            "bms_online_count": int(bms_bank.get("connected_count", 0)) if bms_bank else 0,
            "bms_total_packs": int(bms_bank.get("total_packs", 0)) if bms_bank else 0,
        }
