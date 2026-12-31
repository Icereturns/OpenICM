from __future__ import annotations

import configparser
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

from openicm.database import Database


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _opt_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if f != 0.0 else None
    except (ValueError, TypeError):
        return None


def import_icm_database(source_db_path: Path, target_db: Database, wipe_existing: bool = False) -> Dict[str, int]:
    """Import historical daily, hourly, trend, and log data from a legacy ICMSolar.db."""
    src = sqlite3.connect(str(source_db_path))
    src.row_factory = sqlite3.Row
    stats = {"daily_rows": 0, "hourly_rows": 0, "trend_rows": 0, "log_rows": 0}

    try:
        tables = {
            r[0].upper()
            for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }

        with target_db._lock:
            dst = target_db._connect()
            try:
                if wipe_existing:
                    dst.execute("DELETE FROM daily_totals")
                    dst.execute("DELETE FROM hourly_totals")
                    dst.execute("DELETE FROM trend_samples")
                    dst.commit()
                # 1. DAILY_TOTALS
                if "DAILY_TOTALS" in tables:
                    rows = src.execute("SELECT * FROM DAILY_TOTALS").fetchall()
                    daily_batch = []
                    for r in rows:
                        d = dict(r)
                        rec_date = str(d.get("RECORD_DATE") or "")[:10]
                        if not rec_date:
                            continue
                        grid_kwh = _safe_float(d.get("TOTAL_DAY_GRID_USE"))
                        if grid_kwh == 0.0:
                            grid_kwh = sum(_safe_float(d.get(f"GRID_KWH{i}" if i > 1 else "GRID_KWH")) for i in range(1, 13))
                        if grid_kwh == 0.0:
                            grid_kwh = _safe_float(d.get("GRID_KWH_USED"))
                        load_kwh = _safe_float(d.get("TOTAL_LOAD_LOAD_USE"))
                        if load_kwh == 0.0:
                            load_kwh = sum(_safe_float(d.get(f"KWH_CONSUMED{i}" if i > 1 else "KWH_CONSUMED")) for i in range(1, 13))
                        pv_kwh = _safe_float(d.get("TOTAL_DAY_PV_PRODUSE"))
                        if pv_kwh == 0.0:
                            pv_kwh = sum(_safe_float(d.get(f"SOLAR_KWH_PRODUCED{i}" if i > 1 else "SOLAR_KWH_PRODUCED")) for i in range(1, 13))
                        batt_dis = abs(_safe_float(d.get("BATTERY_USED")))
                        batt_chg = abs(_safe_float(d.get("BATTERY_CHARGE_KWH")))
                        extra = {
                            "inv1_grid_kwh": _safe_float(d.get("GRID_KWH")),
                            "inv2_grid_kwh": _safe_float(d.get("GRID_KWH2")),
                            "inv1_load_kwh": _safe_float(d.get("KWH_CONSUMED")),
                            "inv2_load_kwh": _safe_float(d.get("KWH_CONSUMED2")),
                            "efficiency": _safe_float(d.get("EFFICIENCY")),
                            "dayamp_ah": _safe_float(d.get("DAYAMP_AH")),
                        }
                        daily_batch.append(
                            (
                                rec_date,
                                round(grid_kwh, 4),
                                round(load_kwh, 4),
                                round(pv_kwh, 4),
                                round(_safe_float(d.get("SOLAR_KWH_USED")), 4),
                                round(batt_chg, 4),
                                round(batt_dis, 4),
                                round(_safe_float(d.get("DAY_GRID_EXPORT")), 4),
                                round(_safe_float(d.get("MAX_PV_WATTS")), 1),
                                round(_safe_float(d.get("MAX_LOAD_WATTS")), 1),
                                _opt_float(d.get("Battery_Volts_Min_Day")),
                                _opt_float(d.get("Battery_Volts_MAX_Day")),
                                _opt_float(d.get("SOC_Min_Day")),
                                _opt_float(d.get("SOC_Max_Day")),
                                _opt_float(d.get("Grid_Volt_Min_Day")),
                                _opt_float(d.get("Grid_Volt_MAX_Day")),
                                _opt_float(d.get("Inverter_Temp_MAX_Day")),
                                round(_safe_float(d.get("COST_SAVING")), 2),
                                json.dumps(extra),
                            )
                        )
                    dst.executemany(
                        """
                        INSERT OR REPLACE INTO daily_totals (
                            record_date, grid_kwh, load_kwh, pv_kwh, solar_used_kwh,
                            battery_charge_kwh, battery_discharge_kwh, grid_export_kwh,
                            max_pv_w, max_load_w, min_batt_v, max_batt_v, min_soc, max_soc,
                            min_grid_v, max_grid_v, max_inv_temp, cost_saving, extra_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        daily_batch,
                    )
                    stats["daily_rows"] = len(daily_batch)

                # 2. HOURLY_TOTALS_ICC (unpivot 24 hours)
                if "HOURLY_TOTALS_ICC" in tables:
                    rows = src.execute("SELECT * FROM HOURLY_TOTALS_ICC").fetchall()
                    hourly_batch = []
                    for r in rows:
                        d = dict(r)
                        rec_date = str(d.get("RECORD_DATE") or "")[:10]
                        if not rec_date:
                            continue
                        for h in range(24):
                            g = _safe_float(d.get(f"GRID_WATTS_{h}"))
                            l = _safe_float(d.get(f"LOAD_WATTS_{h}"))
                            p = _safe_float(d.get(f"PV_WATTS_{h}"))
                            c = abs(_safe_float(d.get(f"CHARGE_KW_{h}")))
                            dis = abs(_safe_float(d.get(f"DISCHARGE_KW_{h}")))
                            if g == 0 and l == 0 and p == 0 and c == 0 and dis == 0:
                                continue
                            hourly_batch.append((rec_date, h, round(g, 4), round(l, 4), round(p, 4), round(c, 4), round(dis, 4)))
                    dst.executemany(
                        """
                        INSERT OR REPLACE INTO hourly_totals (
                            record_date, hour, grid_kwh, load_kwh, pv_kwh, charge_kwh, discharge_kwh
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        hourly_batch,
                    )
                    stats["hourly_rows"] = len(hourly_batch)

                # 2b. Original Manie's ICC HOURLY_TOTALS fallback (if HOURLY_TOTALS_ICC had 0 rows)
                if stats["hourly_rows"] == 0 and "HOURLY_TOTALS" in tables:
                    rows = src.execute("SELECT * FROM HOURLY_TOTALS").fetchall()
                    hourly_batch = []
                    for r in rows:
                        d = dict(r)
                        rec_date = str(d.get("RECORD_DATE") or "")[:10]
                        if not rec_date:
                            continue
                        for h in range(24):
                            p = _safe_float(d.get(f"PV_PRODUCED_{h}"))
                            sc = _safe_float(d.get(f"SOLAR_CONSUMED_{h}"))
                            g = _safe_float(d.get(f"GRID_CONSUMED_{h}"))
                            l = sc + g
                            if p == 0 and g == 0 and l == 0:
                                continue
                            hourly_batch.append((rec_date, h, round(g, 4), round(l, 4), round(p, 4), 0.0, 0.0))
                    if hourly_batch:
                        dst.executemany(
                            """
                            INSERT OR REPLACE INTO hourly_totals (
                                record_date, hour, grid_kwh, load_kwh, pv_kwh, charge_kwh, discharge_kwh
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            hourly_batch,
                        )
                        stats["hourly_rows"] = len(hourly_batch)

                # 3. DASHTRENDS (ICM) or MINUTE_VALUES (Original ICC)
                if "DASHTRENDS" in tables:
                    rows = src.execute("SELECT RECORD_DATE, Grid, Load, PV, BATTERY_WATTS FROM DASHTRENDS").fetchall()
                    trend_batch = []
                    for r in rows:
                        ts = str(r["RECORD_DATE"] or "")[:19]
                        if not ts:
                            continue
                        trend_batch.append(
                            (
                                ts,
                                _safe_float(r["Grid"]),
                                _safe_float(r["Load"]),
                                _safe_float(r["PV"]),
                                _safe_float(r["BATTERY_WATTS"]),
                                0.0,
                                0.0,
                                0.0,
                                "Imported",
                            )
                        )
                    dst.executemany(
                        """
                        INSERT OR IGNORE INTO trend_samples (
                            ts, grid_w, load_w, pv_w, battery_w, battery_v, battery_a, battery_soc, inverter_mode
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        trend_batch,
                    )
                    stats["trend_rows"] = len(trend_batch)
                elif "MINUTE_VALUES" in tables:
                    rows = src.execute("SELECT * FROM MINUTE_VALUES").fetchall()
                    trend_batch = []
                    for r in rows:
                        d = dict(r)
                        rd = str(d.get("RECORD_DATE") or "")[:10]
                        rt = str(d.get("RECORD_TIME") or "")[:8]
                        if not rd:
                            continue
                        ts = f"{rd} {rt or '00:00:00'}"
                        load_w = _safe_float(d.get("TOTAL_ACTIVE_POWER"))
                        pv_w = _safe_float(d.get("TOTAL_PV_WATTS"))
                        batt_w = _safe_float(d.get("BATTERY_WATTS"))
                        grid_w = max(0.0, load_w - pv_w + batt_w)
                        trend_batch.append(
                            (
                                ts,
                                round(grid_w, 1),
                                round(load_w, 1),
                                round(pv_w, 1),
                                round(batt_w, 1),
                                round(_safe_float(d.get("BATTERY_VOLTS")), 2),
                                round(_safe_float(d.get("BATTERY_AMPS")), 2),
                                round(_safe_float(d.get("BATTERY_SOC")), 1),
                                str(d.get("WORK_MODE") or "Imported"),
                            )
                        )
                    if trend_batch:
                        dst.executemany(
                            """
                            INSERT OR IGNORE INTO trend_samples (
                                ts, grid_w, load_w, pv_w, battery_w, battery_v, battery_a, battery_soc, inverter_mode
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            trend_batch,
                        )
                        stats["trend_rows"] = len(trend_batch)

                # 4. LOGS
                if "LOGS" in tables:
                    rows = src.execute("SELECT RECORD_DATE, Message FROM LOGS").fetchall()
                    log_batch = []
                    for r in rows:
                        ts = str(r["RECORD_DATE"] or "")[:19]
                        msg = str(r["Message"] or "").strip()
                        if ts and msg:
                            log_batch.append((ts, 0, "icm_import", "ICM_LOG", msg, 1))
                    dst.executemany(
                        """
                        INSERT INTO command_logs (ts, inverter_id, source, command, detail, success)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        log_batch,
                    )
                    stats["log_rows"] = len(log_batch)

                dst.commit()
            finally:
                dst.close()
    finally:
        src.close()

    return stats


def import_icm_schedule_inis(
    target_db: Database,
    grid_times_ini: Optional[Path] = None,
    ac_charge_ini: Optional[Path] = None,
) -> int:
    """Import legacy 24-hour GridTimes.ini and ACChargeSettings.ini into 48 half-hour slots."""
    grid_map: Dict[int, str] = {}
    charge_map: Dict[int, str] = {}

    if grid_times_ini and grid_times_ini.exists():
        cp = configparser.ConfigParser()
        cp.read(str(grid_times_ini), encoding="latin-1")
        if cp.has_section("Time Setup"):
            for h in range(24):
                val = cp.get("Time Setup", f"Hours{h}", fallback="").strip()
                if val == "0":
                    grid_map[h] = "GRID"
                elif val == "1":
                    grid_map[h] = "SUB"
                elif val == "2":
                    grid_map[h] = "SBU"

    if ac_charge_ini and ac_charge_ini.exists():
        cp = configparser.ConfigParser()
        cp.read(str(ac_charge_ini), encoding="latin-1")
        if cp.has_section("Time Setup"):
            for h in range(24):
                val = cp.get("Time Setup", f"Hours{h}", fallback="").strip()
                if val:
                    charge_map[h] = "UTILITY_AND_SOLAR"
                else:
                    charge_map[h] = "SOLAR_ONLY"

    slots = []
    for h in range(24):
        out_mode = grid_map.get(h, "SBU")
        chg_mode = charge_map.get(h, "UTILITY_AND_SOLAR" if out_mode == "GRID" else "SOLAR_ONLY")
        for half in (0, 1):
            slots.append(
                {
                    "slot": h * 2 + half,
                    "output_mode": out_mode,
                    "charger_mode": chg_mode,
                    "ac_charge_amps": 60 if chg_mode != "SOLAR_ONLY" else None,
                }
            )
    target_db.update_schedule(slots)
    return len(slots)
