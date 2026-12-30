from __future__ import annotations

import copy
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openicm.config import DB_PATH, DEFAULT_SETTINGS

# Standard Voltronic / Axpert fault and warning definitions
VOLTRONIC_FAULT_CODES: List[Tuple[str, str, str]] = [
    ("01", "F", "Fan is locked when inverter is off"),
    ("02", "F", "Over temperature"),
    ("03", "F", "Battery voltage is too high"),
    ("04", "F", "Battery voltage is too low"),
    ("05", "F", "Output short circuited or over temperature detected"),
    ("06", "F", "Output voltage is too high"),
    ("07", "F", "Overload time out"),
    ("08", "F", "Bus voltage is too high"),
    ("09", "F", "Bus soft start failed"),
    ("10", "F", "PV over current"),
    ("11", "F", "PV over voltage"),
    ("12", "F", "DC/DC over current"),
    ("51", "F", "Over current or surge"),
    ("52", "F", "Bus voltage is too low"),
    ("53", "F", "Inverter soft start failed"),
    ("55", "F", "Over DC voltage in AC output"),
    ("56", "F", "Battery connection is open"),
    ("57", "F", "Current sensor failed"),
    ("58", "F", "Output voltage is too low"),
    ("60", "F", "Power feedback protection"),
    ("71", "F", "Firmware version inconsistent (parallel)"),
    ("72", "F", "Current sharing fault (parallel)"),
    ("80", "F", "CAN fault (parallel)"),
    ("81", "F", "Host loss (parallel)"),
    ("82", "F", "Synchronization loss (parallel)"),
    ("83", "F", "Battery voltage detected different (parallel)"),
    ("84", "F", "AC input voltage and frequency detected different (parallel)"),
    ("85", "F", "AC output current unbalance (parallel)"),
    ("86", "F", "AC output mode setting is different (parallel)"),
    ("W01", "W", "Inverter fault"),
    ("W02", "W", "Bus over"),
    ("W03", "W", "Bus under"),
    ("W04", "W", "Bus soft fail"),
    ("W05", "W", "Line fail / Utility power failure"),
    ("W06", "W", "OPV short"),
    ("W07", "W", "Inverter voltage too low"),
    ("W08", "W", "Inverter voltage too high"),
    ("W09", "W", "Over temperature"),
    ("W10", "W", "Fan locked"),
    ("W11", "W", "Battery voltage high"),
    ("W12", "W", "Battery low alarm"),
    ("W14", "W", "Battery under shutdown"),
    ("W16", "W", "Overload"),
    ("W17", "W", "EEPROM fault"),
    ("W18", "W", "Inverter over current"),
    ("W19", "W", "Inverter soft fail"),
    ("W20", "W", "Self test fail"),
    ("W21", "W", "OP DC voltage over"),
    ("W22", "W", "Battery open"),
    ("W23", "W", "Current sensor fail"),
    ("W24", "W", "Battery short"),
    ("W25", "W", "Power limit"),
    ("W26", "W", "PV voltage high 1"),
    ("W27", "W", "MPPT overload fault 1"),
    ("W28", "W", "MPPT overload warning 1"),
    ("W29", "W", "Battery too low to charge 1"),
    ("W30", "W", "PV voltage high 2"),
    ("W31", "W", "MPPT overload fault 2"),
    ("W32", "W", "MPPT overload warning 2"),
    ("W33", "W", "Battery too low to charge 2"),
]


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Database:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS schedule_slots (
                        slot INTEGER PRIMARY KEY CHECK(slot >= 0 AND slot < 48),
                        output_mode TEXT NOT NULL DEFAULT 'SBU',
                        charger_mode TEXT NOT NULL DEFAULT 'SOLAR_ONLY',
                        ac_charge_amps INTEGER DEFAULT NULL
                    );

                    CREATE TABLE IF NOT EXISTS trend_samples (
                        ts TEXT PRIMARY KEY,
                        grid_w REAL NOT NULL DEFAULT 0,
                        load_w REAL NOT NULL DEFAULT 0,
                        pv_w REAL NOT NULL DEFAULT 0,
                        battery_w REAL NOT NULL DEFAULT 0,
                        battery_v REAL NOT NULL DEFAULT 0,
                        battery_a REAL NOT NULL DEFAULT 0,
                        battery_soc REAL NOT NULL DEFAULT 0,
                        inverter_mode TEXT DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_trend_ts ON trend_samples(ts);

                    CREATE TABLE IF NOT EXISTS hourly_totals (
                        record_date TEXT NOT NULL,
                        hour INTEGER NOT NULL CHECK(hour >= 0 AND hour < 24),
                        grid_kwh REAL NOT NULL DEFAULT 0,
                        load_kwh REAL NOT NULL DEFAULT 0,
                        pv_kwh REAL NOT NULL DEFAULT 0,
                        charge_kwh REAL NOT NULL DEFAULT 0,
                        discharge_kwh REAL NOT NULL DEFAULT 0,
                        PRIMARY KEY (record_date, hour)
                    );
                    CREATE INDEX IF NOT EXISTS idx_hourly_date ON hourly_totals(record_date);

                    CREATE TABLE IF NOT EXISTS daily_totals (
                        record_date TEXT PRIMARY KEY,
                        grid_kwh REAL NOT NULL DEFAULT 0,
                        load_kwh REAL NOT NULL DEFAULT 0,
                        pv_kwh REAL NOT NULL DEFAULT 0,
                        solar_used_kwh REAL NOT NULL DEFAULT 0,
                        battery_charge_kwh REAL NOT NULL DEFAULT 0,
                        battery_discharge_kwh REAL NOT NULL DEFAULT 0,
                        grid_export_kwh REAL NOT NULL DEFAULT 0,
                        max_pv_w REAL NOT NULL DEFAULT 0,
                        max_load_w REAL NOT NULL DEFAULT 0,
                        min_batt_v REAL DEFAULT NULL,
                        max_batt_v REAL DEFAULT NULL,
                        min_soc REAL DEFAULT NULL,
                        max_soc REAL DEFAULT NULL,
                        min_grid_v REAL DEFAULT NULL,
                        max_grid_v REAL DEFAULT NULL,
                        max_inv_temp REAL DEFAULT NULL,
                        cost_saving REAL NOT NULL DEFAULT 0,
                        extra_json TEXT DEFAULT '{}'
                    );

                    CREATE TABLE IF NOT EXISTS tariff_rates (
                        valid_from TEXT PRIMARY KEY,
                        valid_to TEXT NOT NULL,
                        unit_rate_pence REAL NOT NULL,
                        provider TEXT NOT NULL DEFAULT '',
                        tariff_code TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_tariff_valid_to ON tariff_rates(valid_to);

                    CREATE TABLE IF NOT EXISTS fault_codes (
                        code TEXT PRIMARY KEY,
                        fault_type TEXT NOT NULL,
                        description TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS alarm_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts TEXT NOT NULL,
                        inverter_id INTEGER NOT NULL,
                        code TEXT NOT NULL,
                        severity TEXT NOT NULL,
                        description TEXT NOT NULL,
                        active INTEGER NOT NULL DEFAULT 1,
                        cleared_ts TEXT DEFAULT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_alarm_active ON alarm_events(active, ts);

                    CREATE TABLE IF NOT EXISTS command_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts TEXT NOT NULL,
                        inverter_id INTEGER NOT NULL DEFAULT 0,
                        source TEXT NOT NULL DEFAULT 'system',
                        command TEXT NOT NULL,
                        detail TEXT NOT NULL DEFAULT '',
                        success INTEGER NOT NULL DEFAULT 1
                    );
                    CREATE INDEX IF NOT EXISTS idx_cmd_ts ON command_logs(ts);
                    """
                )

                # Safe auto-migration for temperature & per-inverter telemetry columns on existing databases
                def _ensure_cols(table: str, cols: List[Tuple[str, str]]) -> None:
                    existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                    for col_name, col_def in cols:
                        if col_name not in existing:
                            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

                _ensure_cols(
                    "trend_samples",
                    [
                        ("inv_temp", "REAL DEFAULT NULL"),
                        ("pi_temp", "REAL DEFAULT NULL"),
                        ("batt_temp", "REAL DEFAULT NULL"),
                        ("inv_temps_json", "TEXT DEFAULT '{}'"),
                        ("grid_v", "REAL DEFAULT NULL"),
                        ("pv_v", "REAL DEFAULT NULL"),
                        ("pv_a", "REAL DEFAULT NULL"),
                    ],
                )
                _ensure_cols(
                    "daily_totals",
                    [
                        ("max_pi_temp", "REAL DEFAULT NULL"),
                        ("max_batt_temp", "REAL DEFAULT NULL"),
                        ("avg_inv_temp", "REAL DEFAULT NULL"),
                        ("inv_temps_json", "TEXT DEFAULT '{}'"),
                        ("inv_pv_kwh_json", "TEXT DEFAULT '{}'"),
                        ("inv_load_kwh_json", "TEXT DEFAULT '{}'"),
                    ],
                )
                # One-time sanitization: clear pre-v2.0 bogus Daly floating NTC spikes (> 70 C)
                conn.execute("UPDATE daily_totals SET max_batt_temp = NULL WHERE max_batt_temp > 70.0")

                # Seed 48 default half-hour slots if empty
                slot_cnt = conn.execute("SELECT COUNT(*) FROM schedule_slots").fetchone()[0]
                if slot_cnt == 0:
                    rows = []
                    for slot in range(48):
                        # Default sensible off-peak 00:00-06:00 Grid+Utility, else SBU+Solar Only
                        if slot < 12:
                            rows.append((slot, "GRID", "UTILITY_AND_SOLAR", 60))
                        else:
                            rows.append((slot, "SBU", "SOLAR_ONLY", None))
                    conn.executemany(
                        "INSERT INTO schedule_slots (slot, output_mode, charger_mode, ac_charge_amps) VALUES (?, ?, ?, ?)",
                        rows,
                    )

                # Seed Voltronic fault codes if empty
                fc_cnt = conn.execute("SELECT COUNT(*) FROM fault_codes").fetchone()[0]
                if fc_cnt == 0:
                    conn.executemany(
                        "INSERT OR IGNORE INTO fault_codes (code, fault_type, description) VALUES (?, ?, ?)",
                        VOLTRONIC_FAULT_CODES,
                    )

                conn.commit()
            finally:
                conn.close()

    # ---------- Settings ----------
    def get_settings(self) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT key, value FROM settings").fetchall()
                stored: Dict[str, Any] = {}
                for row in rows:
                    try:
                        stored[row["key"]] = json.loads(row["value"])
                    except Exception:
                        stored[row["key"]] = row["value"]
                return _deep_merge(DEFAULT_SETTINGS, stored)
            finally:
                conn.close()

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            merged = _deep_merge(self.get_settings(), patch)
            conn = self._connect()
            try:
                for section, val in merged.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (section, json.dumps(val)),
                    )
                conn.commit()
                return merged
            finally:
                conn.close()

    # ---------- 48-Slot Schedule ----------
    def get_schedule(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT slot, output_mode, charger_mode, ac_charge_amps FROM schedule_slots ORDER BY slot"
                ).fetchall()
                result = []
                for r in rows:
                    h, m = divmod(r["slot"] * 30, 60)
                    result.append(
                        {
                            "slot": r["slot"],
                            "time": f"{h:02d}:{m:02d}",
                            "output_mode": r["output_mode"],
                            "charger_mode": r["charger_mode"],
                            "ac_charge_amps": r["ac_charge_amps"],
                        }
                    )
                return result
            finally:
                conn.close()

    def update_schedule(self, slots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                for s in slots:
                    slot_idx = int(s["slot"])
                    if 0 <= slot_idx < 48:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO schedule_slots (slot, output_mode, charger_mode, ac_charge_amps)
                            VALUES (?, ?, ?, ?)
                            """,
                            (
                                slot_idx,
                                str(s.get("output_mode", "SBU")).upper(),
                                str(s.get("charger_mode", "SOLAR_ONLY")).upper(),
                                s.get("ac_charge_amps"),
                            ),
                        )
                conn.commit()
            finally:
                conn.close()
        return self.get_schedule()

    # ---------- Trends & Energy Accumulation ----------
    def record_trend_sample(
        self,
        ts: str,
        grid_w: float,
        load_w: float,
        pv_w: float,
        battery_w: float,
        battery_v: float,
        battery_a: float,
        battery_soc: float,
        inverter_mode: str,
        dt_seconds: float = 15.0,
        grid_v: Optional[float] = None,
        inv_temp: Optional[float] = None,
        pi_temp: Optional[float] = None,
        batt_temp: Optional[float] = None,
        inv_temps: Optional[Dict[str, float]] = None,
        inv_pv_w: Optional[Dict[str, float]] = None,
        inv_load_w: Optional[Dict[str, float]] = None,
        pv_v: Optional[float] = None,
        pv_a: Optional[float] = None,
    ) -> None:
        inv_temps_clean = {str(k): round(float(v), 1) for k, v in (inv_temps or {}).items() if v is not None and float(v) > 0}
        inv_temps_str = json.dumps(inv_temps_clean)
        avg_inv_t = (
            round(sum(inv_temps_clean.values()) / len(inv_temps_clean), 1)
            if inv_temps_clean
            else inv_temp
        )
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO trend_samples
                    (ts, grid_w, load_w, pv_w, battery_w, battery_v, battery_a, battery_soc, inverter_mode,
                     inv_temp, pi_temp, batt_temp, inv_temps_json, grid_v, pv_v, pv_a)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts, grid_w, load_w, pv_w, battery_w, battery_v, battery_a, battery_soc, inverter_mode,
                        inv_temp, pi_temp, batt_temp, inv_temps_str, grid_v, pv_v, pv_a,
                    ),
                )

                # Accumulate into hourly_totals and daily_totals
                dt_hours = max(0.0, min(dt_seconds, 300.0)) / 3600.0
                if dt_hours > 0:
                    date_str = ts[:10]
                    hour = int(ts[11:13])
                    grid_kwh = max(0.0, grid_w) * dt_hours / 1000.0
                    export_kwh = max(0.0, -grid_w) * dt_hours / 1000.0
                    load_kwh = max(0.0, load_w) * dt_hours / 1000.0
                    pv_kwh = max(0.0, pv_w) * dt_hours / 1000.0
                    chg_kwh = max(0.0, battery_w) * dt_hours / 1000.0
                    dis_kwh = max(0.0, -battery_w) * dt_hours / 1000.0

                    conn.execute(
                        """
                        INSERT INTO hourly_totals (record_date, hour, grid_kwh, load_kwh, pv_kwh, charge_kwh, discharge_kwh)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(record_date, hour) DO UPDATE SET
                            grid_kwh = grid_kwh + excluded.grid_kwh,
                            load_kwh = load_kwh + excluded.load_kwh,
                            pv_kwh = pv_kwh + excluded.pv_kwh,
                            charge_kwh = charge_kwh + excluded.charge_kwh,
                            discharge_kwh = discharge_kwh + excluded.discharge_kwh
                        """,
                        (date_str, hour, grid_kwh, load_kwh, pv_kwh, chg_kwh, dis_kwh),
                    )

                    # Merge per-inverter daily max temperatures & cumulative PV/Load kWh
                    existing_inv_t: Dict[str, float] = {}
                    existing_inv_pv: Dict[str, float] = {}
                    existing_inv_load: Dict[str, float] = {}
                    prev_row = conn.execute(
                        "SELECT inv_temps_json, inv_pv_kwh_json, inv_load_kwh_json FROM daily_totals WHERE record_date = ?",
                        (date_str,),
                    ).fetchone()
                    if prev_row:
                        for idx_c, target_d in ((0, existing_inv_t), (1, existing_inv_pv), (2, existing_inv_load)):
                            if prev_row[idx_c]:
                                try:
                                    target_d.update({str(k): float(v) for k, v in json.loads(prev_row[idx_c]).items()})
                                except Exception:
                                    pass
                    for k, v in inv_temps_clean.items():
                        existing_inv_t[k] = round(max(float(existing_inv_t.get(k, 0.0)), v), 1)
                    for k, w in (inv_pv_w or {}).items():
                        if w is not None and float(w) > 0:
                            existing_inv_pv[str(k)] = round(existing_inv_pv.get(str(k), 0.0) + (float(w) * dt_hours / 1000.0), 4)
                    for k, w in (inv_load_w or {}).items():
                        if w is not None and float(w) > 0:
                            existing_inv_load[str(k)] = round(existing_inv_load.get(str(k), 0.0) + (float(w) * dt_hours / 1000.0), 4)
                    merged_inv_temps_str = json.dumps(existing_inv_t)
                    merged_inv_pv_str = json.dumps(existing_inv_pv)
                    merged_inv_load_str = json.dumps(existing_inv_load)

                    conn.execute(
                        """
                        INSERT INTO daily_totals (
                            record_date, grid_kwh, load_kwh, pv_kwh, solar_used_kwh,
                            battery_charge_kwh, battery_discharge_kwh, grid_export_kwh,
                            max_pv_w, max_load_w, min_batt_v, max_batt_v, min_soc, max_soc,
                            min_grid_v, max_grid_v, max_inv_temp, max_pi_temp, max_batt_temp,
                            avg_inv_temp, inv_temps_json, inv_pv_kwh_json, inv_load_kwh_json
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(record_date) DO UPDATE SET
                            grid_kwh = grid_kwh + excluded.grid_kwh,
                            load_kwh = load_kwh + excluded.load_kwh,
                            pv_kwh = pv_kwh + excluded.pv_kwh,
                            solar_used_kwh = solar_used_kwh + excluded.solar_used_kwh,
                            battery_charge_kwh = battery_charge_kwh + excluded.battery_charge_kwh,
                            battery_discharge_kwh = battery_discharge_kwh + excluded.battery_discharge_kwh,
                            grid_export_kwh = grid_export_kwh + excluded.grid_export_kwh,
                            max_pv_w = MAX(max_pv_w, excluded.max_pv_w),
                            max_load_w = MAX(max_load_w, excluded.max_load_w),
                            min_batt_v = CASE WHEN min_batt_v IS NULL THEN excluded.min_batt_v ELSE MIN(min_batt_v, excluded.min_batt_v) END,
                            max_batt_v = CASE WHEN max_batt_v IS NULL THEN excluded.max_batt_v ELSE MAX(max_batt_v, excluded.max_batt_v) END,
                            min_soc = CASE WHEN min_soc IS NULL THEN excluded.min_soc ELSE MIN(min_soc, excluded.min_soc) END,
                            max_soc = CASE WHEN max_soc IS NULL THEN excluded.max_soc ELSE MAX(max_soc, excluded.max_soc) END,
                            min_grid_v = CASE WHEN excluded.min_grid_v IS NULL THEN min_grid_v WHEN min_grid_v IS NULL THEN excluded.min_grid_v ELSE MIN(min_grid_v, excluded.min_grid_v) END,
                            max_grid_v = CASE WHEN excluded.max_grid_v IS NULL THEN max_grid_v WHEN max_grid_v IS NULL THEN excluded.max_grid_v ELSE MAX(max_grid_v, excluded.max_grid_v) END,
                            max_inv_temp = CASE WHEN excluded.max_inv_temp IS NULL THEN max_inv_temp WHEN max_inv_temp IS NULL THEN excluded.max_inv_temp ELSE MAX(max_inv_temp, excluded.max_inv_temp) END,
                            max_pi_temp = CASE WHEN excluded.max_pi_temp IS NULL THEN max_pi_temp WHEN max_pi_temp IS NULL THEN excluded.max_pi_temp ELSE MAX(max_pi_temp, excluded.max_pi_temp) END,
                            max_batt_temp = CASE WHEN excluded.max_batt_temp IS NULL THEN max_batt_temp WHEN max_batt_temp IS NULL THEN excluded.max_batt_temp ELSE MAX(max_batt_temp, excluded.max_batt_temp) END,
                            avg_inv_temp = CASE WHEN excluded.avg_inv_temp IS NULL THEN avg_inv_temp ELSE excluded.avg_inv_temp END,
                            inv_temps_json = excluded.inv_temps_json,
                            inv_pv_kwh_json = excluded.inv_pv_kwh_json,
                            inv_load_kwh_json = excluded.inv_load_kwh_json
                        """,
                        (
                            date_str,
                            grid_kwh,
                            load_kwh,
                            pv_kwh,
                            min(pv_kwh, load_kwh),
                            chg_kwh,
                            dis_kwh,
                            export_kwh,
                            pv_w,
                            load_w,
                            battery_v if battery_v > 0 else None,
                            battery_v if battery_v > 0 else None,
                            battery_soc,
                            battery_soc,
                            grid_v if grid_v and grid_v > 0 else None,
                            grid_v if grid_v and grid_v > 0 else None,
                            inv_temp,
                            pi_temp,
                            batt_temp,
                            avg_inv_t,
                            merged_inv_temps_str,
                            merged_inv_pv_str,
                            merged_inv_load_str,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    def get_trends(self, hours: int = 24, date_str: Optional[str] = None, max_points: int = 240) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if date_str:
                    rows = conn.execute(
                        "SELECT * FROM trend_samples WHERE ts >= ? AND ts < ? ORDER BY ts",
                        (f"{date_str} 00:00:00", f"{date_str} 23:59:59.999"),
                    ).fetchall()
                    max_points = max(max_points, 1440)
                else:
                    # Find latest timestamp so imported/historical data still shows nicely if no live samples yet
                    latest = conn.execute("SELECT MAX(ts) FROM trend_samples").fetchone()[0]
                    if not latest:
                        return []
                    try:
                        end_dt = datetime.fromisoformat(latest[:19])
                    except ValueError:
                        end_dt = datetime.now()
                    start_dt = end_dt - timedelta(hours=hours)
                    rows = conn.execute(
                        "SELECT * FROM trend_samples WHERE ts >= ? ORDER BY ts",
                        (start_dt.strftime("%Y-%m-%d %H:%M:%S"),),
                    ).fetchall()
                    if hours <= 24:
                        max_points = max(max_points, 1440)
                items = [dict(r) for r in rows]
                if len(items) > max_points:
                    step = max(1, len(items) // max_points)
                    items = items[::step]
                return items
            finally:
                conn.close()

    def get_history(self, period: str = "daily", days: int = 30, start_date: Optional[str] = None, end_date: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                if not end_date:
                    latest = conn.execute("SELECT MAX(record_date) FROM daily_totals").fetchone()[0]
                    end_date = latest or datetime.now().strftime("%Y-%m-%d")
                if not start_date:
                    end_dt = datetime.strptime(end_date[:10], "%Y-%m-%d")
                    if period == "yearly":
                        start_dt = end_dt - timedelta(days=365 * 10)
                    elif period == "monthly":
                        start_dt = end_dt - timedelta(days=365 * 2)
                    elif period == "weekly":
                        start_dt = end_dt - timedelta(days=7 * 26)
                    else:
                        start_dt = end_dt - timedelta(days=max(1, days - 1))
                    start_date = start_dt.strftime("%Y-%m-%d")

                if period == "daily":
                    rows = conn.execute(
                        """
                        SELECT record_date AS label, grid_kwh, load_kwh, pv_kwh,
                               battery_charge_kwh, battery_discharge_kwh, grid_export_kwh,
                               max_pv_w, max_load_w, min_batt_v, max_batt_v,
                               ROUND((COALESCE(min_batt_v, max_batt_v) + COALESCE(max_batt_v, min_batt_v)) / 2.0, 2) AS avg_batt_v,
                               min_soc, max_soc,
                               ROUND((COALESCE(min_soc, max_soc) + COALESCE(max_soc, min_soc)) / 2.0, 1) AS avg_soc,
                               min_grid_v, max_grid_v,
                               ROUND((COALESCE(min_grid_v, max_grid_v) + COALESCE(max_grid_v, min_grid_v)) / 2.0, 1) AS avg_grid_v,
                               max_inv_temp, COALESCE(avg_inv_temp, max_inv_temp) AS avg_inv_temp,
                               max_pi_temp, max_batt_temp, inv_temps_json, cost_saving
                        FROM daily_totals
                        WHERE record_date >= ? AND record_date <= ?
                        ORDER BY record_date
                        """,
                        (start_date, end_date),
                    ).fetchall()
                elif period == "weekly":
                    rows = conn.execute(
                        """
                        SELECT strftime('%Y-W%W', record_date) AS label,
                               MIN(record_date) AS start_date,
                               MAX(record_date) AS end_date,
                               SUM(grid_kwh) AS grid_kwh,
                               SUM(load_kwh) AS load_kwh,
                               SUM(pv_kwh) AS pv_kwh,
                               SUM(battery_charge_kwh) AS battery_charge_kwh,
                               SUM(battery_discharge_kwh) AS battery_discharge_kwh,
                               SUM(grid_export_kwh) AS grid_export_kwh,
                               MAX(max_pv_w) AS max_pv_w,
                               MAX(max_load_w) AS max_load_w,
                               MIN(min_batt_v) AS min_batt_v,
                               MAX(max_batt_v) AS max_batt_v,
                               ROUND(AVG((COALESCE(min_batt_v, max_batt_v) + COALESCE(max_batt_v, min_batt_v)) / 2.0), 2) AS avg_batt_v,
                               MIN(min_soc) AS min_soc,
                               MAX(max_soc) AS max_soc,
                               ROUND(AVG((COALESCE(min_soc, max_soc) + COALESCE(max_soc, min_soc)) / 2.0), 1) AS avg_soc,
                               MIN(min_grid_v) AS min_grid_v,
                               MAX(max_grid_v) AS max_grid_v,
                               ROUND(AVG((COALESCE(min_grid_v, max_grid_v) + COALESCE(max_grid_v, min_grid_v)) / 2.0), 1) AS avg_grid_v,
                               MAX(max_inv_temp) AS max_inv_temp,
                               ROUND(AVG(COALESCE(avg_inv_temp, max_inv_temp)), 1) AS avg_inv_temp,
                               MAX(max_pi_temp) AS max_pi_temp,
                               MAX(max_batt_temp) AS max_batt_temp,
                               SUM(cost_saving) AS cost_saving
                        FROM daily_totals
                        WHERE record_date >= ? AND record_date <= ?
                        GROUP BY label
                        ORDER BY label
                        """,
                        (start_date, end_date),
                    ).fetchall()
                elif period == "monthly":
                    rows = conn.execute(
                        """
                        SELECT substr(record_date, 1, 7) AS label,
                               SUM(grid_kwh) AS grid_kwh,
                               SUM(load_kwh) AS load_kwh,
                               SUM(pv_kwh) AS pv_kwh,
                               SUM(battery_charge_kwh) AS battery_charge_kwh,
                               SUM(battery_discharge_kwh) AS battery_discharge_kwh,
                               SUM(grid_export_kwh) AS grid_export_kwh,
                               MAX(max_pv_w) AS max_pv_w,
                               MAX(max_load_w) AS max_load_w,
                               MIN(min_batt_v) AS min_batt_v,
                               MAX(max_batt_v) AS max_batt_v,
                               ROUND(AVG((COALESCE(min_batt_v, max_batt_v) + COALESCE(max_batt_v, min_batt_v)) / 2.0), 2) AS avg_batt_v,
                               MIN(min_soc) AS min_soc,
                               MAX(max_soc) AS max_soc,
                               ROUND(AVG((COALESCE(min_soc, max_soc) + COALESCE(max_soc, min_soc)) / 2.0), 1) AS avg_soc,
                               MIN(min_grid_v) AS min_grid_v,
                               MAX(max_grid_v) AS max_grid_v,
                               ROUND(AVG((COALESCE(min_grid_v, max_grid_v) + COALESCE(max_grid_v, min_grid_v)) / 2.0), 1) AS avg_grid_v,
                               MAX(max_inv_temp) AS max_inv_temp,
                               ROUND(AVG(COALESCE(avg_inv_temp, max_inv_temp)), 1) AS avg_inv_temp,
                               MAX(max_pi_temp) AS max_pi_temp,
                               MAX(max_batt_temp) AS max_batt_temp,
                               SUM(cost_saving) AS cost_saving
                        FROM daily_totals
                        WHERE record_date >= ? AND record_date <= ?
                        GROUP BY label
                        ORDER BY label
                        """,
                        (start_date, end_date),
                    ).fetchall()
                else:  # yearly
                    rows = conn.execute(
                        """
                        SELECT substr(record_date, 1, 4) AS label,
                               SUM(grid_kwh) AS grid_kwh,
                               SUM(load_kwh) AS load_kwh,
                               SUM(pv_kwh) AS pv_kwh,
                               SUM(battery_charge_kwh) AS battery_charge_kwh,
                               SUM(battery_discharge_kwh) AS battery_discharge_kwh,
                               SUM(grid_export_kwh) AS grid_export_kwh,
                               MAX(max_pv_w) AS max_pv_w,
                               MAX(max_load_w) AS max_load_w,
                               MIN(min_batt_v) AS min_batt_v,
                               MAX(max_batt_v) AS max_batt_v,
                               ROUND(AVG((COALESCE(min_batt_v, max_batt_v) + COALESCE(max_batt_v, min_batt_v)) / 2.0), 2) AS avg_batt_v,
                               MIN(min_soc) AS min_soc,
                               MAX(max_soc) AS max_soc,
                               ROUND(AVG((COALESCE(min_soc, max_soc) + COALESCE(max_soc, min_soc)) / 2.0), 1) AS avg_soc,
                               MIN(min_grid_v) AS min_grid_v,
                               MAX(max_grid_v) AS max_grid_v,
                               ROUND(AVG((COALESCE(min_grid_v, max_grid_v) + COALESCE(max_grid_v, min_grid_v)) / 2.0), 1) AS avg_grid_v,
                               MAX(max_inv_temp) AS max_inv_temp,
                               ROUND(AVG(COALESCE(avg_inv_temp, max_inv_temp)), 1) AS avg_inv_temp,
                               MAX(max_pi_temp) AS max_pi_temp,
                               MAX(max_batt_temp) AS max_batt_temp,
                               SUM(cost_saving) AS cost_saving
                        FROM daily_totals
                        WHERE record_date >= ? AND record_date <= ?
                        GROUP BY label
                        ORDER BY label
                        """,
                        (start_date, end_date),
                    ).fetchall()

                items = [dict(r) for r in rows]
                totals = {
                    "grid_kwh": round(sum(float(i.get("grid_kwh") or 0) for i in items), 2),
                    "load_kwh": round(sum(float(i.get("load_kwh") or 0) for i in items), 2),
                    "pv_kwh": round(sum(float(i.get("pv_kwh") or 0) for i in items), 2),
                    "battery_charge_kwh": round(sum(float(i.get("battery_charge_kwh") or 0) for i in items), 2),
                    "battery_discharge_kwh": round(sum(float(i.get("battery_discharge_kwh") or 0) for i in items), 2),
                    "grid_export_kwh": round(sum(float(i.get("grid_export_kwh") or 0) for i in items), 2),
                }
                bounds = conn.execute(
                    "SELECT MIN(record_date) AS min_date, MAX(record_date) AS max_date, COUNT(*) AS count FROM daily_totals"
                ).fetchone()
                return {
                    "period": period,
                    "start_date": start_date,
                    "end_date": end_date,
                    "totals": totals,
                    "items": items,
                    "bounds": dict(bounds) if bounds else {},
                }
            finally:
                conn.close()

    def get_day_detail(self, record_date: str) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                daily = conn.execute(
                    "SELECT * FROM daily_totals WHERE record_date = ?", (record_date,)
                ).fetchone()
                hourly_rows = conn.execute(
                    "SELECT * FROM hourly_totals WHERE record_date = ? ORDER BY hour",
                    (record_date,),
                ).fetchall()
                hourly_map = {r["hour"]: dict(r) for r in hourly_rows}
                hourly = []
                for h in range(24):
                    if h in hourly_map:
                        hourly.append(hourly_map[h])
                    else:
                        hourly.append(
                            {
                                "record_date": record_date,
                                "hour": h,
                                "grid_kwh": 0.0,
                                "load_kwh": 0.0,
                                "pv_kwh": 0.0,
                                "charge_kwh": 0.0,
                                "discharge_kwh": 0.0,
                            }
                        )
                return {
                    "record_date": record_date,
                    "daily": dict(daily) if daily else None,
                    "hourly": hourly,
                }
            finally:
                conn.close()

    # ---------- Tariff Rates ----------
    def save_tariff_rates(self, rates: List[Dict[str, Any]], provider: str, tariff_code: str) -> int:
        with self._lock:
            conn = self._connect()
            try:
                count = 0
                for r in rates:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO tariff_rates (valid_from, valid_to, unit_rate_pence, provider, tariff_code)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (r["valid_from"], r["valid_to"], float(r["unit_rate_pence"]), provider, tariff_code),
                    )
                    count += 1
                # Prune rates older than 7 days
                cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
                conn.execute("DELETE FROM tariff_rates WHERE valid_to < ?", (cutoff,))
                conn.commit()
                return count
            finally:
                conn.close()

    def get_tariff_rates(self, hours_back: int = 4, hours_ahead: int = 36) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                now = datetime.now(timezone.utc)
                start = (now - timedelta(hours=hours_back)).strftime("%Y-%m-%dT%H:%M:%SZ")
                end = (now + timedelta(hours=hours_ahead)).strftime("%Y-%m-%dT%H:%M:%SZ")
                rows = conn.execute(
                    """
                    SELECT valid_from, valid_to, unit_rate_pence, provider, tariff_code
                    FROM tariff_rates
                    WHERE valid_to >= ? AND valid_from <= ?
                    ORDER BY valid_from
                    """,
                    (start, end),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_current_tariff_rate(self, now_utc: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        now = now_utc or datetime.now(timezone.utc)
        now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT valid_from, valid_to, unit_rate_pence, provider, tariff_code
                    FROM tariff_rates
                    WHERE valid_from <= ? AND valid_to > ?
                    ORDER BY valid_from DESC
                    LIMIT 1
                    """,
                    (now_iso, now_iso),
                ).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    # ---------- Alarms & Command Logs ----------
    def sync_active_alarms(self, inverter_id: int, current_alarms: List[Dict[str, str]]) -> None:
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        current_codes = {a["code"] for a in current_alarms}
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT id, code FROM alarm_events WHERE inverter_id = ? AND active = 1",
                    (inverter_id,),
                ).fetchall()
                existing_codes = {r["code"]: r["id"] for r in existing}

                # Clear resolved alarms
                for code, row_id in existing_codes.items():
                    if code not in current_codes:
                        conn.execute(
                            "UPDATE alarm_events SET active = 0, cleared_ts = ? WHERE id = ?",
                            (now_iso, row_id),
                        )

                # Insert new alarms
                for a in current_alarms:
                    if a["code"] not in existing_codes:
                        conn.execute(
                            """
                            INSERT INTO alarm_events (ts, inverter_id, code, severity, description, active)
                            VALUES (?, ?, ?, ?, ?, 1)
                            """,
                            (now_iso, inverter_id, a["code"], a["severity"], a["description"]),
                        )
                conn.commit()
            finally:
                conn.close()

    def get_alarms(self, active_only: bool = False, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if active_only:
                    rows = conn.execute(
                        "SELECT * FROM alarm_events WHERE active = 1 ORDER BY ts DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM alarm_events ORDER BY active DESC, ts DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def acknowledge_alarms(self, inverter_id: Optional[int] = None) -> int:
        """Mark historical/acknowledged alarm rows as cleared in the app DB."""
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            conn = self._connect()
            try:
                if inverter_id is not None:
                    cur = conn.execute(
                        "UPDATE alarm_events SET active = 0, cleared_ts = COALESCE(cleared_ts, ?) WHERE active = 1 AND inverter_id = ?",
                        (now_iso, inverter_id),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE alarm_events SET active = 0, cleared_ts = COALESCE(cleared_ts, ?) WHERE active = 1",
                        (now_iso,),
                    )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def clear_alarm_history(self) -> int:
        """Delete resolved/past alarms from alarm_events while leaving currently active hardware alarms intact."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM alarm_events WHERE active = 0")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def log_command(
        self,
        command: str,
        detail: str = "",
        inverter_id: int = 0,
        source: str = "system",
        success: bool = True,
    ) -> None:
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO command_logs (ts, inverter_id, source, command, detail, success)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (now_iso, inverter_id, source, command, detail, 1 if success else 0),
                )
                conn.commit()
            finally:
                conn.close()

    def get_command_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM command_logs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_today_solar_summary(self, today_str: str) -> Dict[str, float]:
        """Lightweight lookup of today's cumulative solar kWh & peak PV W for the Solar KPI breathing display."""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT pv_kwh, max_pv_w, grid_kwh, load_kwh, battery_charge_kwh, battery_discharge_kwh
                    FROM daily_totals WHERE record_date = ?
                    """,
                    (today_str,),
                ).fetchone()
                if not row:
                    return {
                        "pv_kwh": 0.0, "peak_pv_w": 0.0, "grid_kwh": 0.0,
                        "load_kwh": 0.0, "battery_charge_kwh": 0.0, "battery_discharge_kwh": 0.0,
                    }
                return {
                    "pv_kwh": round(float(row["pv_kwh"] or 0.0), 2),
                    "peak_pv_w": round(float(row["max_pv_w"] or 0.0), 0),
                    "grid_kwh": round(float(row["grid_kwh"] or 0.0), 2),
                    "load_kwh": round(float(row["load_kwh"] or 0.0), 2),
                    "battery_charge_kwh": round(float(row["battery_charge_kwh"] or 0.0), 2),
                    "battery_discharge_kwh": round(float(row["battery_discharge_kwh"] or 0.0), 2),
                }
            finally:
                conn.close()

    def get_kpi_deep_stats(self, today_str: str) -> Dict[str, Any]:
        """Return comprehensive Today, 30-Day, All-Time, and Record stats for the 4 tappable KPI Deep-Stats tiles."""
        with self._lock:
            conn = self._connect()
            try:
                today_row = conn.execute(
                    "SELECT * FROM daily_totals WHERE record_date = ?",
                    (today_str,),
                ).fetchone()
                today = dict(today_row) if today_row else {
                    "record_date": today_str,
                    "grid_kwh": 0.0, "load_kwh": 0.0, "pv_kwh": 0.0,
                    "solar_used_kwh": 0.0, "battery_charge_kwh": 0.0, "battery_discharge_kwh": 0.0,
                    "max_pv_w": 0.0, "max_load_w": 0.0,
                    "min_batt_v": None, "max_batt_v": None,
                    "min_soc": None, "max_soc": None,
                    "min_grid_v": None, "max_grid_v": None,
                    "max_inv_temp": None,
                }

                row_30 = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS days,
                        COALESCE(SUM(pv_kwh), 0) AS pv_kwh,
                        COALESCE(SUM(load_kwh), 0) AS load_kwh,
                        COALESCE(SUM(grid_kwh), 0) AS grid_kwh,
                        COALESCE(SUM(battery_charge_kwh), 0) AS battery_charge_kwh,
                        COALESCE(SUM(battery_discharge_kwh), 0) AS battery_discharge_kwh,
                        COALESCE(MAX(max_pv_w), 0) AS max_pv_w,
                        COALESCE(MAX(max_load_w), 0) AS max_load_w
                    FROM daily_totals
                    WHERE record_date >= date(?, '-29 days')
                    """,
                    (today_str,),
                ).fetchone()

                row_all = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS days,
                        MIN(record_date) AS first_date,
                        COALESCE(SUM(pv_kwh), 0) AS pv_kwh,
                        COALESCE(SUM(load_kwh), 0) AS load_kwh,
                        COALESCE(SUM(grid_kwh), 0) AS grid_kwh,
                        COALESCE(SUM(battery_charge_kwh), 0) AS battery_charge_kwh,
                        COALESCE(SUM(battery_discharge_kwh), 0) AS battery_discharge_kwh
                    FROM daily_totals
                    """
                ).fetchone()

                rec_peak_pv = conn.execute(
                    "SELECT record_date, max_pv_w FROM daily_totals ORDER BY max_pv_w DESC LIMIT 1"
                ).fetchone()
                rec_best_pv_day = conn.execute(
                    "SELECT record_date, pv_kwh FROM daily_totals ORDER BY pv_kwh DESC LIMIT 1"
                ).fetchone()
                rec_peak_load = conn.execute(
                    "SELECT record_date, max_load_w FROM daily_totals ORDER BY max_load_w DESC LIMIT 1"
                ).fetchone()
                rec_high_grid = conn.execute(
                    "SELECT record_date, grid_kwh FROM daily_totals ORDER BY grid_kwh DESC LIMIT 1"
                ).fetchone()

                # Aggregate per-inverter Today & 30-Day PV/Load kWh
                per_inv_today_pv: Dict[str, float] = {}
                per_inv_today_load: Dict[str, float] = {}
                per_inv_30d_pv: Dict[str, float] = {}
                per_inv_30d_load: Dict[str, float] = {}
                try:
                    if today.get("inv_pv_kwh_json"):
                        per_inv_today_pv = {str(k): round(float(v), 2) for k, v in json.loads(today["inv_pv_kwh_json"]).items()}
                    if today.get("inv_load_kwh_json"):
                        per_inv_today_load = {str(k): round(float(v), 2) for k, v in json.loads(today["inv_load_kwh_json"]).items()}
                except Exception:
                    pass
                rows_30_inv = conn.execute(
                    "SELECT inv_pv_kwh_json, inv_load_kwh_json FROM daily_totals WHERE record_date >= date(?, '-29 days')",
                    (today_str,),
                ).fetchall()
                for r30 in rows_30_inv:
                    try:
                        if r30[0]:
                            for k, v in json.loads(r30[0]).items():
                                per_inv_30d_pv[str(k)] = round(per_inv_30d_pv.get(str(k), 0.0) + float(v), 2)
                        if r30[1]:
                            for k, v in json.loads(r30[1]).items():
                                per_inv_30d_load[str(k)] = round(per_inv_30d_load.get(str(k), 0.0) + float(v), 2)
                    except Exception:
                        pass

                return {
                    "today": today,
                    "last_30d": dict(row_30) if row_30 else {},
                    "all_time": dict(row_all) if row_all else {},
                    "per_inv_today_pv_kwh": per_inv_today_pv,
                    "per_inv_30d_pv_kwh": per_inv_30d_pv,
                    "per_inv_today_load_kwh": per_inv_today_load,
                    "per_inv_30d_load_kwh": per_inv_30d_load,
                    "records": {
                        "peak_pv_w": round(float(rec_peak_pv["max_pv_w"] or 0), 0) if rec_peak_pv else 0,
                        "peak_pv_date": rec_peak_pv["record_date"] if rec_peak_pv else "--",
                        "best_pv_kwh": round(float(rec_best_pv_day["pv_kwh"] or 0), 2) if rec_best_pv_day else 0,
                        "best_pv_date": rec_best_pv_day["record_date"] if rec_best_pv_day else "--",
                        "peak_load_w": round(float(rec_peak_load["max_load_w"] or 0), 0) if rec_peak_load else 0,
                        "peak_load_date": rec_peak_load["record_date"] if rec_peak_load else "--",
                        "high_grid_kwh": round(float(rec_high_grid["grid_kwh"] or 0), 2) if rec_high_grid else 0,
                        "high_grid_date": rec_high_grid["record_date"] if rec_high_grid else "--",
                    },
                }
            finally:
                conn.close()

    def get_db_size_mb(self) -> float:
        """Return total SQLite database size (including WAL/SHM if present) in MB."""
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.db_path) + suffix)
            try:
                if p.exists():
                    total += p.stat().st_size
            except Exception:
                pass
        return round(total / (1024.0 * 1024.0), 2)

    def prune_old_trends(
        self,
        older_than_days: Optional[int] = None,
        trim_oldest_days: Optional[int] = None,
    ) -> int:
        """
        Safely prune high-resolution 15s `trend_samples` without EVER touching
        `hourly_totals` or `daily_totals` (long-term energy history is always preserved).
        Always retains at least the most recent 7 days of high-res trends.
        """
        with self._lock:
            conn = self._connect()
            try:
                safe_floor = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
                cutoff: Optional[str] = None
                if older_than_days and int(older_than_days) > 0:
                    days = max(7, int(older_than_days))
                    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
                elif trim_oldest_days and int(trim_oldest_days) > 0:
                    row = conn.execute("SELECT MIN(ts) FROM trend_samples").fetchone()
                    min_ts = row[0] if row else None
                    if not min_ts:
                        return 0
                    try:
                        min_dt = datetime.fromisoformat(str(min_ts)[:19])
                    except ValueError:
                        return 0
                    cand = (min_dt + timedelta(days=int(trim_oldest_days))).strftime("%Y-%m-%d %H:%M:%S")
                    cutoff = min(cand, safe_floor)
                if not cutoff:
                    return 0
                cur = conn.execute("DELETE FROM trend_samples WHERE ts < ?", (cutoff,))
                deleted = int(cur.rowcount or 0)
                conn.commit()
                if deleted > 0:
                    try:
                        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    except Exception:
                        pass
                return deleted
            finally:
                conn.close()
