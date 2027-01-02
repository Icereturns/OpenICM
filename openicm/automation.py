from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import time
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore


def resolve_local_now(tz_name: str = "auto", now_utc: Optional[datetime] = None) -> datetime:
    """
    DST-proof local time resolver (handles BST <-> GMT and worldwide DST transitions
    automatically without needing a process restart).
    """
    if hasattr(time, "tzset"):
        try:
            time.tzset()
        except Exception:
            pass
    utc_dt = now_utc or datetime.now(timezone.utc)
    tz_clean = (tz_name or "auto").strip()
    if tz_clean and tz_clean.lower() != "auto" and ZoneInfo is not None:
        try:
            return utc_dt.astimezone(ZoneInfo(tz_clean))
        except Exception:
            pass
    return utc_dt.astimezone()

from openicm.database import Database
from openicm.drivers.base import InverterDriver, SystemTelemetry


@dataclass
class ManualOverride:
    output_mode: str  # "GRID" | "SBU" | "SUB"
    charger_mode: str  # "SOLAR_ONLY" | "UTILITY_AND_SOLAR" | "UTILITY_FIRST"
    ac_charge_amps: Optional[int]
    expires_at: datetime
    reason: str = "Manual override"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "output_mode": self.output_mode,
            "charger_mode": self.charger_mode,
            "ac_charge_amps": self.ac_charge_amps,
            "expires_at": self.expires_at.strftime("%Y-%m-%d %H:%M:%S"),
            "reason": self.reason,
        }


@dataclass
class ControlDecision:
    slot: int
    slot_time: str
    output_mode: str
    charger_mode: str
    ac_charge_amps: Optional[int]
    source: str  # "override" | "soc_guard" | "tariff_plunge" | "tariff_cheap" | "tariff_cheapest_n" | "tariff_expensive" | "schedule" | "disabled"
    reason: str
    current_rate_pence: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def get_current_slot(now_local: Optional[datetime] = None) -> int:
    dt = now_local or datetime.now()
    return dt.hour * 2 + (1 if dt.minute >= 30 else 0)


class AutomationEngine:
    """Evaluates 48 half-hour schedules, dynamic tariffs, SOC guardrails, and manual overrides."""

    def __init__(self, db: Database):
        self.db = db
        self.override: Optional[ManualOverride] = None
        self.last_decision: Optional[ControlDecision] = None
        self._last_applied: Optional[tuple] = None

    def set_override(
        self,
        output_mode: str,
        charger_mode: str,
        duration_minutes: int = 60,
        ac_charge_amps: Optional[int] = None,
        reason: str = "Manual override",
    ) -> ManualOverride:
        settings = self.db.get_settings()
        tz_name = str(settings.get("system", {}).get("timezone") or "auto")
        now_local = resolve_local_now(tz_name)
        expires = now_local + timedelta(minutes=max(1, duration_minutes))
        self.override = ManualOverride(
            output_mode=output_mode.upper(),
            charger_mode=charger_mode.upper(),
            ac_charge_amps=ac_charge_amps,
            expires_at=expires,
            reason=reason,
        )
        self._last_applied = None  # force immediate re-apply
        return self.override

    def clear_override(self) -> None:
        self.override = None
        self._last_applied = None

    def evaluate(
        self,
        telemetry: Optional[SystemTelemetry],
        now_local: Optional[datetime] = None,
        now_utc: Optional[datetime] = None,
    ) -> ControlDecision:
        settings = self.db.get_settings()
        tz_name = str(settings.get("system", {}).get("timezone") or "auto")
        dt_utc = now_utc or datetime.now(timezone.utc)
        dt_local = now_local or resolve_local_now(tz_name, dt_utc)
        slot = get_current_slot(dt_local)
        h, m = divmod(slot * 30, 60)
        slot_time = f"{h:02d}:{m:02d}"

        auto = settings.get("automation", {})
        soc = telemetry.battery_soc if telemetry else 50.0
        cur_rate_row = self.db.get_current_tariff_rate(dt_utc)
        cur_rate = float(cur_rate_row["unit_rate_pence"]) if cur_rate_row else None

        # 1. Manual override takes top priority
        if self.override is not None:
            exp = self.override.expires_at
            cmp_now = dt_local
            if (cmp_now.tzinfo is None) != (exp.tzinfo is None):
                cmp_now = cmp_now.replace(tzinfo=None)
                exp = exp.replace(tzinfo=None)
            if cmp_now < exp:
                return ControlDecision(
                    slot=slot,
                    slot_time=slot_time,
                    output_mode=self.override.output_mode,
                    charger_mode=self.override.charger_mode,
                    ac_charge_amps=self.override.ac_charge_amps,
                    source="override",
                    reason=f"{self.override.reason} (until {self.override.expires_at.strftime('%H:%M')})",
                    current_rate_pence=cur_rate,
                )
            else:
                self.override = None

        if not auto.get("enabled", True):
            return ControlDecision(
                slot=slot,
                slot_time=slot_time,
                output_mode="SBU",
                charger_mode="SOLAR_ONLY",
                ac_charge_amps=None,
                source="disabled",
                reason="Automation paused",
                current_rate_pence=cur_rate,
            )

        # 2. SOC Low Guardrail
        if auto.get("use_soc_guard", False):
            soc_to_grid = float(auto.get("soc_to_grid", 25))
            if soc <= soc_to_grid:
                return ControlDecision(
                    slot=slot,
                    slot_time=slot_time,
                    output_mode="GRID",
                    charger_mode="UTILITY_AND_SOLAR",
                    ac_charge_amps=int(auto.get("tariff_cheap_charge_amps", 40)),
                    source="soc_guard",
                    reason=f"Battery SOC {soc:.0f}% <= {soc_to_grid:.0f}% low guard",
                    current_rate_pence=cur_rate,
                )

        # 3. Dynamic Tariff Engine
        if auto.get("use_dynamic_tariff", False) and cur_rate is not None:
            plunge_thresh = float(auto.get("tariff_plunge_threshold_pence", 0.0))
            cheap_thresh = float(auto.get("tariff_price_threshold_pence", 12.0))
            cheapest_n = int(auto.get("tariff_cheapest_n_slots", 0) or 0)
            stop_soc = float(auto.get("soc_stop_ac_charge", 95))

            is_plunge = cur_rate <= plunge_thresh
            is_cheap = cur_rate <= cheap_thresh
            is_cheapest_n = False

            if cheapest_n > 0 and cur_rate_row:
                upcoming = self.db.get_tariff_rates(hours_back=1, hours_ahead=24)
                if upcoming:
                    sorted_rates = sorted(upcoming, key=lambda r: float(r["unit_rate_pence"]))
                    top_valid_froms = {r["valid_from"] for r in sorted_rates[:cheapest_n]}
                    is_cheapest_n = cur_rate_row["valid_from"] in top_valid_froms

            if is_plunge:
                chg = "SOLAR_ONLY" if (auto.get("use_soc_guard") and soc >= stop_soc) else "UTILITY_AND_SOLAR"
                return ControlDecision(
                    slot=slot,
                    slot_time=slot_time,
                    output_mode="GRID",
                    charger_mode=chg,
                    ac_charge_amps=int(auto.get("tariff_plunge_charge_amps", 80)),
                    source="tariff_plunge",
                    reason=f"Plunge tariff {cur_rate:.2f} <= {plunge_thresh:.2f}",
                    current_rate_pence=cur_rate,
                )

            if is_cheap or is_cheapest_n:
                chg = "SOLAR_ONLY" if (auto.get("use_soc_guard") and soc >= stop_soc) else "UTILITY_AND_SOLAR"
                src = "tariff_cheap" if is_cheap else "tariff_cheapest_n"
                why = (
                    f"Cheap tariff {cur_rate:.2f} <= {cheap_thresh:.2f}"
                    if is_cheap
                    else f"In cheapest {cheapest_n} slots ({cur_rate:.2f})"
                )
                return ControlDecision(
                    slot=slot,
                    slot_time=slot_time,
                    output_mode="GRID",
                    charger_mode=chg,
                    ac_charge_amps=int(auto.get("tariff_cheap_charge_amps", 60)),
                    source=src,
                    reason=why,
                    current_rate_pence=cur_rate,
                )

            return ControlDecision(
                slot=slot,
                slot_time=slot_time,
                output_mode="SBU",
                charger_mode="SOLAR_ONLY",
                ac_charge_amps=None,
                source="tariff_expensive",
                reason=f"Tariff {cur_rate:.2f} > {cheap_thresh:.2f} -> SBU / Solar Only",
                current_rate_pence=cur_rate,
            )

        # 4. 48-Slot Half-Hour Static Schedule (primary or fallback)
        if auto.get("use_time_schedule", True) or auto.get("fallback_to_schedule", True):
            schedule = self.db.get_schedule()
            slot_cfg = schedule[slot] if slot < len(schedule) else {"output_mode": "SBU", "charger_mode": "SOLAR_ONLY", "ac_charge_amps": None}
            chg = slot_cfg["charger_mode"]
            if auto.get("use_soc_guard", False) and soc >= float(auto.get("soc_stop_ac_charge", 95)):
                chg = "SOLAR_ONLY"
            fallback_note = " (tariff fallback)" if (auto.get("use_dynamic_tariff") and cur_rate is None) else ""
            return ControlDecision(
                slot=slot,
                slot_time=slot_time,
                output_mode=slot_cfg["output_mode"],
                charger_mode=chg,
                ac_charge_amps=slot_cfg.get("ac_charge_amps"),
                source="schedule",
                reason=f"Half-hour slot {slot_time}{fallback_note}",
                current_rate_pence=cur_rate,
            )

        return ControlDecision(
            slot=slot,
            slot_time=slot_time,
            output_mode="SBU",
            charger_mode="SOLAR_ONLY",
            ac_charge_amps=None,
            source="disabled",
            reason="No active rule",
            current_rate_pence=cur_rate,
        )

    def apply(self, driver: InverterDriver, telemetry: Optional[SystemTelemetry]) -> ControlDecision:
        decision = self.evaluate(telemetry)
        self.last_decision = decision

        if decision.source == "disabled":
            return decision

        desired_key = (decision.output_mode, decision.charger_mode, decision.ac_charge_amps)
        if desired_key == self._last_applied:
            return decision

        invs = telemetry.inverters if telemetry else []
        has_main = any(i.role == "main" for i in invs)
        has_chargers = any(i.role == "charger_only" for i in invs)

        ok1, ok2 = True, True
        if has_main or not invs:
            role_arg = "main" if has_main else None
            ok1, msg1 = driver.set_output_priority(decision.output_mode, role=role_arg)
            self.db.log_command(
                command=f"SET_OUTPUT_{decision.output_mode}",
                detail=f"[Main] {decision.reason} | {msg1}",
                source=decision.source,
                success=ok1,
            )

            ok2, msg2 = driver.set_charger_priority(decision.charger_mode, role=role_arg)
            self.db.log_command(
                command=f"SET_CHARGER_{decision.charger_mode}",
                detail=f"[Main] {decision.reason} | {msg2}",
                source=decision.source,
                success=ok2,
            )

            if decision.ac_charge_amps is not None and int(decision.ac_charge_amps) > 0 and decision.charger_mode != "SOLAR_ONLY":
                ok3, msg3 = driver.set_max_ac_charge_amps(int(decision.ac_charge_amps), role=role_arg)
                self.db.log_command(
                    command=f"SET_AC_AMPS_{decision.ac_charge_amps}",
                    detail=f"[Main] {decision.reason} | {msg3}",
                    source=decision.source,
                    success=ok3,
                )

        # Dedicated charger-only units (e.g. 3-phase standalone battery chargers):
        # Only toggle Utility Charging ON/OFF — never change their output source priority!
        if has_chargers:
            chg_mode = "UTILITY_AND_SOLAR" if decision.charger_mode != "SOLAR_ONLY" else "SOLAR_ONLY"
            ok_c, msg_c = driver.set_charger_priority(chg_mode, role="charger_only")
            self.db.log_command(
                command=f"CHARGERS_{chg_mode}",
                detail=f"[Charger-Only Bank] {decision.reason} | {msg_c}",
                source=decision.source,
                success=ok_c,
            )
            if decision.ac_charge_amps is not None and chg_mode != "SOLAR_ONLY":
                ok_ca, msg_ca = driver.set_max_ac_charge_amps(int(decision.ac_charge_amps), role="charger_only")
                self.db.log_command(
                    command=f"CHARGERS_AC_AMPS_{decision.ac_charge_amps}",
                    detail=f"[Charger-Only Bank] {decision.reason} | {msg_ca}",
                    source=decision.source,
                    success=ok_ca,
                )

        if ok1 and ok2:
            self._last_applied = desired_key
        return decision
