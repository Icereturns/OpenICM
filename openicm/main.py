from __future__ import annotations

import asyncio
import csv
import functools
import io
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from openicm import __version__
from openicm.auth import AuthManager, SESSION_COOKIE_NAME
from openicm.automation import AutomationEngine, resolve_local_now
from openicm.bms.base import BMSDriver, BMSTelemetry
from openicm.bms.ble_bms import (
    BLEAK_AVAILABLE,
    BluetoothBMSDriver,
    get_ble_next_reset_in_sec,
    get_ble_resets_today,
    list_bluetooth_adapters,
    report_ble_bank_round,
    scan_ble_bms_devices_sync,
)
from openicm.bms.daly import DalyBMSDriver
from openicm.bms.jk_bms import JKBMSDriver
from openicm.bms.pylontech import PylontechBMSDriver
from openicm.bms.seplos_pace import SeplosPaceBMSDriver
from openicm.bms.simulator import SimulatorBMSDriver
from openicm.bms.victron_vedirect import VictronVEDirectDriver
from openicm.config import BASE_DIR, DATA_DIR, DEV_MODE, STATIC_DIR
from openicm.database import Database
from openicm.drivers.base import InverterDriver, SystemTelemetry
from openicm.drivers.deye_modbus import DeyeModbusDriver
from openicm.drivers.growatt_modbus import GrowattModbusDriver
from openicm.drivers.models import get_catalog_payload, get_model_spec
from openicm.drivers.simulator import SimulatorDriver
from openicm.drivers.voltronic_pi16_pi17 import VoltronicPI16PI17Driver
from openicm.drivers.voltronic_pi18 import VoltronicPI18Driver
from openicm.drivers.voltronic_pi30 import VoltronicPI30Driver
from openicm.importer import import_icm_database, import_icm_schedule_inis
from openicm.integrations.emoncms import post_to_emoncms
from openicm.integrations.mqtt_client import MQTTBridge
from openicm.soc_tracker import BatterySocTracker
from openicm.tariffs.generic_json import GENERIC_PRESETS, GenericJSONTariffProvider
from openicm.tariffs.octopus import OctopusTariffProvider
from openicm.updater import (
    apply_update_from_dir,
    check_github_release,
    download_github_release_zip,
    extract_zip_to_staging,
    inspect_staging_dir,
    schedule_service_restart,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("openicm")


async def _to_thread(func, *args, **kwargs):
    """Python 3.8+ compatible equivalent of asyncio.to_thread."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, functools.partial(func, *args, **kwargs))


class OverrideRequest(BaseModel):
    output_mode: str = "GRID"
    charger_mode: str = "UTILITY_AND_SOLAR"
    duration_minutes: int = 60
    ac_charge_amps: Optional[int] = None
    reason: str = "Manual override"


class InverterControlRequest(BaseModel):
    inverter_id: Optional[int] = None
    role: Optional[str] = None  # None = all, or "main" | "charger_only" | "standalone"
    output_priority: Optional[str] = None
    charger_priority: Optional[str] = None
    max_ac_charge_amps: Optional[int] = None
    max_total_charge_amps: Optional[int] = None
    bulk_voltage: Optional[float] = None
    float_voltage: Optional[float] = None
    back_to_grid_voltage: Optional[float] = None
    back_to_discharge_voltage: Optional[float] = None
    overload_restart: Optional[bool] = None
    overtemp_restart: Optional[bool] = None
    advanced_features: Optional[Dict[str, Any]] = None


class SimAlarmRequest(BaseModel):
    inverter_id: int = 1
    code: str = "W10"
    severity: str = "warning"
    description: str = "Fan locked"


def _read_pi_temp_c() -> Optional[float]:
    """Read Raspberry Pi / Linux CPU temperature in °C from thermal_zone0 (None if unavailable)."""
    try:
        p = Path("/sys/class/thermal/thermal_zone0/temp")
        if p.exists():
            raw = p.read_text(encoding="utf-8").strip()
            if raw:
                return round(float(raw) / 1000.0, 1)
    except Exception:
        pass
    return None


class OpenICMRuntime:
    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()
        self.auth = AuthManager(self.db.db_path)
        self.automation = AutomationEngine(self.db)
        self.soc_tracker = BatterySocTracker()
        self.driver: InverterDriver = self._build_driver()
        self.bms_drivers: List[tuple] = self._build_bms_drivers()
        self.latest_telemetry: Optional[SystemTelemetry] = None
        self.latest_bms_bank: Optional[Dict[str, Any]] = None
        self.latest_pi_temp_c: Optional[float] = _read_pi_temp_c()
        self.acknowledged_alarms: Set[tuple] = set()
        self.latest_github_update: Optional[Dict[str, Any]] = None
        self.ws_clients: Set[WebSocket] = set()
        self.mqtt = MQTTBridge(on_mode_command=self._handle_mqtt_mode)
        self._tasks: List[asyncio.Task] = []
        self._stop_event = asyncio.Event()
        self._last_trend_ts: float = 0.0
        self._last_mqtt_ts: float = 0.0
        self._last_emon_ts: float = 0.0
        self.last_tariff_refresh: Optional[str] = None
        self.last_tariff_error: Optional[str] = None

    def _build_driver(self) -> InverterDriver:
        settings = self.db.get_settings()
        hw = settings.get("hardware", {})
        drv_type = str(hw.get("driver", "voltronic_pi30")).lower()
        if drv_type == "simulator" and DEV_MODE:
            return SimulatorDriver(hw)
        if drv_type == "voltronic_pi18":
            return VoltronicPI18Driver(hw)
        if drv_type == "voltronic_pi17":
            return VoltronicPI16PI17Driver(hw, protocol="pi17")
        if drv_type == "voltronic_pi16":
            return VoltronicPI16PI17Driver(hw, protocol="pi16")
        if drv_type == "deye_modbus":
            return DeyeModbusDriver(hw)
        if drv_type == "growatt_modbus":
            return GrowattModbusDriver(hw)
        # Both voltronic_pi30 and voltronic_pi30max use VoltronicPI30Driver
        return VoltronicPI30Driver(hw)

    def _build_single_bms(self, pack_cfg: Dict[str, Any], ble_adapter: str = "") -> Optional[BMSDriver]:
        drv = str(pack_cfg.get("driver", "none")).lower()
        if drv == "simulator":
            return SimulatorBMSDriver(pack_cfg) if DEV_MODE else None
        if drv == "daly":
            return DalyBMSDriver(pack_cfg)
        if drv == "jk_bms":
            return JKBMSDriver(pack_cfg)
        if drv == "pylontech":
            return PylontechBMSDriver(pack_cfg)
        if drv == "victron_vedirect":
            return VictronVEDirectDriver(pack_cfg)
        if drv == "seplos_pace":
            return SeplosPaceBMSDriver(pack_cfg)
        if drv in ("jk_ble", "daly_ble", "jbd_ble"):
            return BluetoothBMSDriver(pack_cfg, protocol=drv, adapter=ble_adapter)
        return None

    def _build_bms_drivers(self) -> List[tuple]:
        settings = self.db.get_settings()
        bms_cfg = settings.get("bms", {})
        ble_adapter = str(bms_cfg.get("ble_adapter") or "").strip()
        packs = bms_cfg.get("packs")
        if packs is None:
            # Backward compatibility for single-pack configs
            if bms_cfg.get("driver") and bms_cfg.get("driver") != "none":
                packs = [dict(bms_cfg, id=1, name="Battery 1")]
            else:
                packs = []
        drivers: List[tuple] = []
        for idx, p in enumerate(packs):
            pid = int(p.get("id", idx + 1))
            pname = str(p.get("name") or f"Battery {pid}")
            drv = self._build_single_bms(p, ble_adapter=ble_adapter)
            if drv is not None:
                drivers.append((pid, pname, drv))
        ble_drivers = [d for _, _, d in drivers if isinstance(d, BluetoothBMSDriver)]
        for ble_idx, bdrv in enumerate(ble_drivers):
            bdrv.configure_round_robin(len(ble_drivers), ble_idx)
        return drivers

    def _handle_mqtt_mode(self, payload: str) -> None:
        cmd = payload.strip().upper()
        if cmd in ("GRID", "UTILITY", "0"):
            self.automation.set_override("GRID", "UTILITY_AND_SOLAR", 60, reason="MQTT SetMode")
        elif cmd in ("SBU", "BATTERY", "2"):
            self.automation.set_override("SBU", "SOLAR_ONLY", 60, reason="MQTT SetMode")
        elif cmd in ("AUTO", "CLEAR"):
            self.automation.clear_override()

    def reload_hardware_and_integrations(self) -> None:
        try:
            self.driver.disconnect()
        except Exception:
            pass
        for _, _, drv in self.bms_drivers:
            try:
                drv.disconnect()
            except Exception:
                pass
        self.driver = self._build_driver()
        self.driver.connect()
        self.bms_drivers = self._build_bms_drivers()
        for _, _, drv in self.bms_drivers:
            drv.connect()
        settings = self.db.get_settings()
        self.mqtt.configure(settings.get("integrations", {}).get("mqtt", {}))

    async def refresh_tariffs(self, custom_cfg: Optional[Dict[str, Any]] = None, save: bool = True) -> Dict[str, Any]:
        settings = self.db.get_settings()
        t_cfg = custom_cfg if custom_cfg is not None else settings.get("tariff", {})
        provider_name = t_cfg.get("provider", "octopus")

        if provider_name == "octopus":
            provider = OctopusTariffProvider(t_cfg.get("octopus", {}))
        elif provider_name == "generic_json":
            provider = GenericJSONTariffProvider(t_cfg.get("generic_json", {}))
        else:
            return {"ok": True, "provider": "none", "count": 0, "rates": []}

        label, rates = await provider.fetch_rates()
        rate_dicts = [r.to_dict() for r in rates]
        if save and rate_dicts:
            self.db.save_tariff_rates(rate_dicts, provider_name, label)
            self.last_tariff_refresh = time.strftime("%Y-%m-%d %H:%M:%S")
            self.last_tariff_error = None
        return {
            "ok": True,
            "provider": provider_name,
            "tariff_code": label,
            "count": len(rate_dicts),
            "rates": rate_dicts[:48],
        }

    def get_status_payload(self) -> Dict[str, Any]:
        tel_dict = self.latest_telemetry.to_dict() if self.latest_telemetry else None
        decision = self.automation.last_decision.to_dict() if self.automation.last_decision else None
        override = self.automation.override.to_dict() if self.automation.override else None
        cur_rate = self.db.get_current_tariff_rate()
        settings = self.db.get_settings()
        tz_name = str(settings.get("system", {}).get("timezone") or "auto")
        local_now = resolve_local_now(tz_name)
        tz_abbr = local_now.tzname() or ""
        today_str = local_now.strftime("%Y-%m-%d")
        now_m = time.monotonic()
        if not hasattr(self, "_today_solar_cache") or (now_m - getattr(self, "_today_solar_ts", 0.0)) >= 20.0:
            self._today_solar_cache = self.db.get_today_solar_summary(today_str)
            self._today_solar_ts = now_m
        today_solar = dict(self._today_solar_cache)
        if tel_dict and float(tel_dict.get("total_pv_w") or 0) > today_solar.get("peak_pv_w", 0):
            today_solar["peak_pv_w"] = round(float(tel_dict["total_pv_w"]), 0)
        # Refresh cached Tailscale key-expiry summary every 15 minutes (for mandatory-blue Dashboard banner)
        if not hasattr(self, "_ts_expiry_cache") or (now_m - getattr(self, "_ts_expiry_ts", 0.0)) >= 900.0:
            self._ts_expiry_cache = _read_tailscale_status_sync()
            self._ts_expiry_ts = now_m
        # Refresh cached SD card / disk storage health every 15 minutes
        if not hasattr(self, "_storage_cache") or (now_m - getattr(self, "_storage_ts", 0.0)) >= 900.0:
            self._storage_cache = self._read_storage_health()
            self._storage_ts = now_m
        ts_st = self._ts_expiry_cache or {}
        ts_expiry = {
            "connected": bool(ts_st.get("connected")),
            "key_expiry_disabled": bool(ts_st.get("key_expiry_disabled")),
            "days_until_expiry": ts_st.get("days_until_expiry"),
            "key_expiry_date": ts_st.get("key_expiry_date") or "",
        }
        return {
            "version": __version__,
            "dev_mode": DEV_MODE,
            "telemetry": tel_dict,
            "today_solar": today_solar,
            "tailscale_expiry": ts_expiry,
            "storage": self._storage_cache,
            "bms": self.latest_bms_bank,
            "decision": decision,
            "override": override,
            "current_tariff": cur_rate,
            "last_tariff_refresh": self.last_tariff_refresh,
            "last_tariff_error": self.last_tariff_error,
            "site_name": settings.get("system", {}).get("site_name", "OpenICM"),
            "energy_unit": str(settings.get("system", {}).get("energy_unit") or "kwh"),
            "currency_symbol": settings.get("system", {}).get("currency_symbol", "£"),
            "tariff_unit": settings.get("system", {}).get("tariff_unit", "p/kWh"),
            "timezone": tz_name,
            "timezone_abbr": tz_abbr,
            "automation_enabled": bool(settings.get("automation", {}).get("enabled", True)),
            "soc_method": self.soc_tracker.get_status(settings, self.latest_bms_bank),
            "active_model_id": str(settings.get("hardware", {}).get("model") or "mks_5k"),
            "active_model": get_model_spec(str(settings.get("hardware", {}).get("model") or "mks_5k")),
            "pi_temp_c": self.latest_pi_temp_c,
            "ble_status": self.get_ble_status(),
            "github_update": self.latest_github_update,
        }

    def get_ble_status(self) -> Dict[str, Any]:
        ble_drvs = [d for _, _, d in self.bms_drivers if isinstance(d, BluetoothBMSDriver)]
        now = time.monotonic()
        rem = max((max(0.0, d.paused_until_mono - now) for d in ble_drvs), default=0.0)
        bms_cfg = self.db.get_settings().get("bms", {})
        return {
            "bleak_available": BLEAK_AVAILABLE,
            "ble_pack_count": len(ble_drvs),
            "paused": rem > 0.5,
            "pause_remaining_sec": int(round(rem)),
            "resets_today": get_ble_resets_today(),
            "next_reset_in_sec": get_ble_next_reset_in_sec(),
            "adapters": list_bluetooth_adapters(),
            "selected_adapter": str(bms_cfg.get("ble_adapter") or ""),
        }

    async def _broadcast_ws(self, payload: Dict[str, Any]) -> None:
        if not self.ws_clients:
            return
        dead: List[WebSocket] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    def _read_storage_health(self) -> Dict[str, Any]:
        """Check SD card / disk free space and SQLite DB size."""
        try:
            usage = shutil.disk_usage(str(DATA_DIR))
            free_mb = round(usage.free / (1024.0 * 1024.0), 1)
            total_mb = round(usage.total / (1024.0 * 1024.0), 1)
            used_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
        except Exception:
            free_mb, total_mb, used_pct = 0.0, 0.0, 0.0
        db_mb = self.db.get_db_size_mb()
        return {
            "free_mb": free_mb,
            "total_mb": total_mb,
            "used_pct": used_pct,
            "db_size_mb": db_mb,
            "low_disk": total_mb > 0 and free_mb < 1000.0,
            "critical_disk": total_mb > 0 and free_mb < 500.0,
        }

    def _run_storage_maintenance(self, settings: Dict[str, Any]) -> None:
        """Apply optional trend retention and auto-trim oldest 15s trends if disk drops below 500 MB free."""
        st = self._read_storage_health()
        self._storage_cache = st
        self._storage_ts = time.monotonic()
        ret_days = int((settings.get("system") or {}).get("trend_retention_days") or 0)
        if ret_days > 0:
            deleted = self.db.prune_old_trends(older_than_days=ret_days)
            if deleted > 0:
                logger.info("Trend retention (%dd): pruned %d old 15s trend rows", ret_days, deleted)
        if st.get("critical_disk"):
            # Free space by trimming oldest 30d of 15s trend_samples (never touching daily/hourly totals!)
            deleted = self.db.prune_old_trends(trim_oldest_days=30)
            if deleted > 0:
                logger.warning(
                    "Low disk space (%.0f MB free): auto-trimmed %d oldest 15s trend rows (daily/hourly history preserved)",
                    st["free_mb"],
                    deleted,
                )
                self.db.log_command(
                    "STORAGE_TRIM",
                    f"Low disk ({st['free_mb']:.0f} MB free): auto-trimmed {deleted} oldest 15s trend rows",
                    0,
                    "system",
                    True,
                )
                self._storage_cache = self._read_storage_health()

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            settings = self.db.get_settings()
            poll_sec = max(1, int(settings.get("system", {}).get("poll_interval_sec", 3)))
            trend_sec = max(5, int(settings.get("system", {}).get("trend_log_interval_sec", 15)))
            try:
                tel = await _to_thread(self.driver.poll)

                # Poll all configured BMS packs (1 to 16+ batteries)
                if self.bms_drivers:
                    n_packs = len(self.bms_drivers)
                    pack_dicts: List[Dict[str, Any]] = []
                    connected_packs: List[BMSTelemetry] = []
                    all_bms_alarms: List[Dict[str, Any]] = []

                    for pid, pname, drv in self.bms_drivers:
                        # Split simulated bank current evenly across packs
                        per_pack_amps = tel.battery_amps / max(1, n_packs)
                        bms_tel = await _to_thread(
                            drv.poll,
                            tel.battery_voltage,
                            per_pack_amps,
                            tel.battery_soc,
                        )
                        d = bms_tel.to_dict()
                        d["pack_id"] = pid
                        d["name"] = pname if not bms_tel.name else bms_tel.name
                        pack_dicts.append(d)

                        if bms_tel.connected:
                            connected_packs.append(bms_tel)
                            self.db.sync_active_alarms(-pid, [a.to_dict() for a in bms_tel.alarms])
                            for a in bms_tel.alarms:
                                item = {
                                    "inverter_id": -pid,
                                    "inverter_name": pname,
                                    "pack_id": pid,
                                    "pack_name": pname,
                                    "code": a.code,
                                    "severity": a.severity,
                                    "description": a.description,
                                }
                                all_bms_alarms.append(item)
                                tel.active_alarms.append(item)

                    ble_total = sum(1 for _, _, drv in self.bms_drivers if isinstance(drv, BluetoothBMSDriver))
                    ble_online = sum(
                        1
                        for (_, _, drv), pd in zip(self.bms_drivers, pack_dicts)
                        if isinstance(drv, BluetoothBMSDriver) and pd.get("connected")
                    )
                    if ble_total > 0:
                        await _to_thread(report_ble_bank_round, ble_total, ble_online)

                    if connected_packs:
                        total_cap = sum(p.capacity_ah for p in connected_packs)
                        if total_cap > 0:
                            weighted_soc = sum(p.soc * p.capacity_ah for p in connected_packs) / total_cap
                        else:
                            weighted_soc = sum(p.soc for p in connected_packs) / len(connected_packs)
                        avg_v = sum(p.pack_voltage for p in connected_packs) / len(connected_packs)
                        tot_i = sum(p.pack_current for p in connected_packs)
                        tot_w = sum(p.pack_watts for p in connected_packs)
                        tot_rem = sum(p.remaining_ah for p in connected_packs)
                        max_delta = max((p.cell_delta_mv for p in connected_packs), default=0.0)
                        min_cells = [p.min_cell_v for p in connected_packs if p.min_cell_v > 0]
                        max_cells = [p.max_cell_v for p in connected_packs if p.max_cell_v > 0]

                        self.latest_bms_bank = {
                            "connected_count": len(connected_packs),
                            "total_packs": n_packs,
                            "avg_voltage": round(avg_v, 2),
                            "total_current": round(tot_i, 2),
                            "total_watts": round(tot_w, 1),
                            "weighted_soc": round(weighted_soc, 1),
                            "total_remaining_ah": round(tot_rem, 1),
                            "total_capacity_ah": round(total_cap, 1),
                            "max_cell_delta_mv": round(max_delta, 1),
                            "worst_min_cell_v": round(min(min_cells), 4) if min_cells else 0.0,
                            "worst_max_cell_v": round(max(max_cells), 4) if max_cells else 0.0,
                            "alarms": all_bms_alarms,
                            "packs": pack_dicts,
                        }

                        bms_cfg = settings.get("bms", {})
                        soc_mode = str(bms_cfg.get("soc_mode") or "coulomb").lower()
                        if soc_mode == "rs485" and bms_cfg.get("use_as_primary_soc", True):
                            if avg_v > 0:
                                tel.battery_voltage = round(avg_v, 2)
                            tel.battery_amps = round(tot_i, 2)
                            tel.total_battery_w = round(tot_w, 1)
                    else:
                        self.latest_bms_bank = {
                            "connected_count": 0,
                            "total_packs": n_packs,
                            "avg_voltage": 0.0,
                            "total_current": 0.0,
                            "total_watts": 0.0,
                            "weighted_soc": 0.0,
                            "total_remaining_ah": 0.0,
                            "total_capacity_ah": 0.0,
                            "max_cell_delta_mv": 0.0,
                            "worst_min_cell_v": 0.0,
                            "worst_max_cell_v": 0.0,
                            "alarms": [],
                            "packs": pack_dicts,
                        }
                else:
                    self.latest_bms_bank = None

                # Pull user's actual Back-to-Battery & Back-to-Grid thresholds from the first synced inverter
                btb_v: Optional[float] = None
                btg_v: Optional[float] = None
                for inv in tel.inverters:
                    if inv.connected and inv.settings_synced:
                        if inv.back_to_discharge_voltage > 5.0:
                            btb_v = inv.back_to_discharge_voltage
                        if inv.back_to_grid_voltage > 5.0:
                            btg_v = inv.back_to_grid_voltage
                        break

                # Compute Battery SOC using user's chosen method (voltage | coulomb | rs485)
                computed_soc, soc_patch = self.soc_tracker.update(
                    settings=settings,
                    battery_voltage=tel.battery_voltage,
                    battery_amps=tel.battery_amps,
                    inverter_soc=tel.battery_soc,
                    bms_bank=self.latest_bms_bank,
                    back_to_battery_v=btb_v,
                    back_to_grid_v=btg_v,
                )
                tel.battery_soc = computed_soc
                if soc_patch:
                    self.db.update_settings({"bms": soc_patch})

                # Sync active alarms per inverter & suppress alarms acknowledged in-app from Dashboard banner
                current_hw_keys = {(int(a.get("inverter_id", 0)), str(a.get("code", ""))) for a in tel.active_alarms}
                self.acknowledged_alarms.intersection_update(current_hw_keys)
                tel.active_alarms = [
                    a for a in tel.active_alarms
                    if (int(a.get("inverter_id", 0)), str(a.get("code", ""))) not in self.acknowledged_alarms
                ]
                # Publish latest_telemetry ONLY after BMS SOC & alarm suppression are applied (no 75%->32% flash!)
                self.latest_telemetry = tel
                for inv in tel.inverters:
                    self.db.sync_active_alarms(
                        inv.inverter_id,
                        [a.to_dict() for a in inv.alarms],
                    )

                # Read Raspberry Pi CPU temperature & BMS battery temperature (prefer cell NTC sensors <= 70C)
                self.latest_pi_temp_c = _read_pi_temp_c()
                cell_temps: List[float] = []
                mos_temps: List[float] = []
                if self.latest_bms_bank and self.latest_bms_bank.get("packs"):
                    for pk in self.latest_bms_bank["packs"]:
                        if pk.get("connected"):
                            for tv in (pk.get("temperatures_c") or []):
                                if tv is not None and -20.0 <= float(tv) <= 70.0:
                                    cell_temps.append(float(tv))
                            mv = pk.get("mos_temp_c")
                            if mv is not None and 0.0 < float(mv) <= 70.0:
                                mos_temps.append(float(mv))
                batt_temps = cell_temps if cell_temps else mos_temps
                max_batt_temp = round(max(batt_temps), 1) if batt_temps else None
                per_inv_temps = {
                    str(inv.inverter_id): round(float(inv.heatsink_temp_c), 1)
                    for inv in tel.inverters
                    if inv.connected and inv.heatsink_temp_c > 0
                }
                per_inv_pv_w = {
                    str(inv.inverter_id): round(float(inv.total_pv_watts), 1)
                    for inv in tel.inverters
                    if inv.connected and inv.total_pv_watts > 0
                }
                per_inv_load_w = {
                    str(inv.inverter_id): round(float(inv.ac_output_active_w), 1)
                    for inv in tel.inverters
                    if inv.connected and inv.ac_output_active_w > 0
                }
                pv_volts_list = [
                    float(v)
                    for inv in tel.inverters
                    if inv.connected
                    for v in (inv.pv1_voltage, inv.pv2_voltage)
                    if v and float(v) > 10.0
                ]
                avg_pv_v = round(sum(pv_volts_list) / len(pv_volts_list), 1) if pv_volts_list else 0.0
                sum_pv_a = round(
                    sum(
                        max(0.0, float(inv.pv1_current or 0.0)) + max(0.0, float(inv.pv2_current or 0.0))
                        for inv in tel.inverters
                        if inv.connected
                    ),
                    1,
                )
                if sum_pv_a <= 0.0 and avg_pv_v > 10.0 and tel.total_pv_w > 0:
                    sum_pv_a = round(float(tel.total_pv_w) / avg_pv_v, 1)

                # Run automation decision
                await _to_thread(self.automation.apply, self.driver, tel)

                now_mono = time.monotonic()
                # Only record live telemetry to history when using real hardware (never pollute history with Simulator data!)
                if tel.driver != "simulator" and now_mono - self._last_trend_ts >= trend_sec:
                    dt = (now_mono - self._last_trend_ts) if self._last_trend_ts > 0 else float(trend_sec)
                    self._last_trend_ts = now_mono
                    self.db.record_trend_sample(
                        ts=tel.timestamp,
                        grid_w=tel.total_grid_w,
                        load_w=tel.total_load_w,
                        pv_w=tel.total_pv_w,
                        battery_w=tel.total_battery_w,
                        battery_v=tel.battery_voltage,
                        battery_a=tel.battery_amps,
                        battery_soc=tel.battery_soc,
                        inverter_mode=tel.system_mode,
                        dt_seconds=dt,
                        grid_v=tel.grid_voltage,
                        inv_temp=tel.max_temp_c if tel.max_temp_c > 0 else None,
                        pi_temp=self.latest_pi_temp_c,
                        batt_temp=max_batt_temp,
                        inv_temps=per_inv_temps,
                        inv_pv_w=per_inv_pv_w,
                        inv_load_w=per_inv_load_w,
                        pv_v=avg_pv_v,
                        pv_a=sum_pv_a,
                    )

                if not hasattr(self, "_last_storage_maint_ts") or (now_mono - self._last_storage_maint_ts) >= 3600.0:
                    self._last_storage_maint_ts = now_mono
                    await _to_thread(self._run_storage_maintenance, settings)

                mqtt_cfg = settings.get("integrations", {}).get("mqtt", {})
                if mqtt_cfg.get("enabled") and now_mono - self._last_mqtt_ts >= max(2, int(mqtt_cfg.get("publish_interval_sec", 5))):
                    self._last_mqtt_ts = now_mono
                    tz_n = str(settings.get("system", {}).get("timezone") or "auto")
                    today_s = resolve_local_now(tz_n).strftime("%Y-%m-%d")
                    today_row = self.db.get_kpi_deep_stats(today_s).get("today", {})
                    self.mqtt.publish_telemetry(
                        tel,
                        bms_bank=self.latest_bms_bank,
                        today_energy={
                            "pv_kwh": round(float(today_row.get("pv_kwh") or 0), 3),
                            "load_kwh": round(float(today_row.get("load_kwh") or 0), 3),
                            "grid_kwh": round(float(today_row.get("grid_kwh") or 0), 3),
                            "battery_charge_kwh": round(float(today_row.get("battery_charge_kwh") or 0), 3),
                            "battery_discharge_kwh": round(float(today_row.get("battery_discharge_kwh") or 0), 3),
                        },
                        pi_temp_c=self.latest_pi_temp_c,
                    )

                emon_cfg = settings.get("integrations", {}).get("emoncms", {})
                if emon_cfg.get("enabled") and now_mono - self._last_emon_ts >= max(5, int(emon_cfg.get("interval_sec", 10))):
                    self._last_emon_ts = now_mono
                    asyncio.create_task(post_to_emoncms(emon_cfg, tel))

                await self._broadcast_ws(self.get_status_payload())
            except Exception as exc:
                logger.exception("Poll loop error: %s", exc)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=poll_sec)
            except asyncio.TimeoutError:
                pass

    async def _tariff_loop(self) -> None:
        while not self._stop_event.is_set():
            settings = self.db.get_settings()
            t_cfg = settings.get("tariff", {})
            refresh_mins = max(5, int(t_cfg.get("refresh_minutes", 30)))
            if t_cfg.get("provider") in ("octopus", "generic_json") and settings.get("automation", {}).get("use_dynamic_tariff"):
                try:
                    await self.refresh_tariffs()
                except Exception as exc:
                    self.last_tariff_error = str(exc)
                    logger.warning("Tariff refresh failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=refresh_mins * 60)
            except asyncio.TimeoutError:
                pass

    async def _github_update_loop(self) -> None:
        # Initial silent check 25 seconds after startup, then once every 12 hours
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=25)
            return
        except asyncio.TimeoutError:
            pass
        while not self._stop_event.is_set():
            try:
                settings = self.db.get_settings()
                repo = str(settings.get("system", {}).get("github_repo") or "Icereturns/OpenICM").strip()
                if repo:
                    info = await _to_thread(check_github_release, repo, __version__)
                    if info.get("ok"):
                        self.latest_github_update = info
            except Exception:
                # Stay completely silent if Raspberry Pi is offline
                pass
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=12 * 3600)
            except asyncio.TimeoutError:
                pass

    async def start(self) -> None:
        # On Linux/Raspberry Pi, ensure USB autosuspend is disabled on first boot (non-blocking, best-effort)
        if sys.platform.startswith("linux"):
            import threading

            def _ensure_usb_awake() -> None:
                try:
                    usb_cmd = (
                        "grep -q 'ATTR{power/control}' /etc/udev/rules.d/99-openicm-usb.rules 2>/dev/null "
                        "|| echo 'ACTION==\"add\", SUBSYSTEM==\"usb\", ATTR{power/control}=\"on\"' "
                        "| sudo -n tee -a /etc/udev/rules.d/99-openicm-usb.rules >/dev/null 2>&1; "
                        "sudo -n udevadm control --reload-rules >/dev/null 2>&1 || true; "
                        "for f in /sys/bus/usb/devices/*/power/control; do echo on | sudo -n tee \"$f\" >/dev/null 2>&1 || true; done; "
                        "U=\"${USER:-pi}\"; "
                        "[ -f /etc/sudoers.d/openicm-bluetooth ] "
                        "|| (echo \"$U ALL=(root) NOPASSWD: /usr/bin/systemctl restart bluetooth, /bin/systemctl restart bluetooth, /usr/bin/hciconfig hci0 reset, /usr/sbin/hciconfig hci0 reset\" "
                        "| sudo -n tee /etc/sudoers.d/openicm-bluetooth >/dev/null 2>&1 && sudo -n chmod 0440 /etc/sudoers.d/openicm-bluetooth >/dev/null 2>&1 || true)"
                    )
                    subprocess.run(["bash", "-c", usb_cmd], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception:
                    pass

            threading.Thread(target=_ensure_usb_awake, name="openicm-usb-wake", daemon=True).start()

        self.driver.connect()
        for _, _, drv in self.bms_drivers:
            drv.connect()
        settings = self.db.get_settings()
        self.mqtt.configure(settings.get("integrations", {}).get("mqtt", {}))
        self._stop_event.clear()
        self._tasks = [
            asyncio.create_task(self._poll_loop()),
            asyncio.create_task(self._tariff_loop()),
            asyncio.create_task(self._github_update_loop()),
        ]

    async def stop(self) -> None:
        self._stop_event.set()
        for t in self._tasks:
            t.cancel()
        self.mqtt.stop()
        for _, _, drv in self.bms_drivers:
            drv.disconnect()
        self.driver.disconnect()


runtime = OpenICMRuntime()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await runtime.start()
    try:
        yield
    finally:
        await runtime.stop()


app = FastAPI(title="OpenICM", version=__version__, lifespan=lifespan)

PUBLIC_API_PATHS = {"/api/health", "/api/auth/me", "/api/auth/login", "/api/auth/logout"}
VIEWER_ALLOWED_GET_PATHS = {
    "/api/status",
    "/api/kpi-stats",
    "/api/history/trends",
    "/api/history/summary",
    "/api/history/day",
    "/api/hardware/catalog",
}


@app.middleware("http")
async def role_access_middleware(request: Request, call_next):
    path = request.url.path
    # Static assets, root HTML, and auth endpoints are always reachable
    if not path.startswith("/api/") or path in PUBLIC_API_PATHS:
        return await call_next(request)

    # Zero-friction open mode until the first Administrator account is created
    if not runtime.auth.is_enabled():
        return await call_next(request)

    token = request.cookies.get(SESSION_COOKIE_NAME)
    sess = runtime.auth.get_session(token)
    if not sess:
        return JSONResponse({"detail": "Authentication required"}, status_code=401)

    role = sess["role"]
    method = request.method.upper()

    if role == "admin":
        return await call_next(request)

    if role == "viewer":
        if method == "GET" and path in VIEWER_ALLOWED_GET_PATHS:
            return await call_next(request)
        return JSONResponse({"detail": "Viewer account can only view the front Dashboard"}, status_code=403)

    # Regular User ("user"): read-only access to all tabs (except admin user list), no writes allowed
    if role == "user":
        if method == "GET" and not path.startswith("/api/users"):
            return await call_next(request)
        return JSONResponse({"detail": "Regular User accounts are read-only and cannot modify settings"}, status_code=403)

    return JSONResponse({"detail": "Forbidden"}, status_code=403)


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------- Authentication & Role-Based User Management ----------
@app.get("/api/auth/me")
async def auth_me(request: Request):
    enabled = runtime.auth.is_enabled()
    if not enabled:
        return {"auth_enabled": False, "authenticated": True, "user": {"id": 0, "username": "Open Access", "role": "admin"}}
    sess = runtime.auth.get_session(request.cookies.get(SESSION_COOKIE_NAME))
    if not sess:
        return {"auth_enabled": True, "authenticated": False, "user": None}
    return {"auth_enabled": True, "authenticated": True, "user": sess}


@app.post("/api/auth/login")
async def auth_login(payload: Dict[str, Any], request: Request, response: Response):
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    remember = bool(payload.get("remember", True))
    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{client_ip}:{username.lower()}"
    wait_sec = runtime.auth.check_rate_limit(rate_key)
    if wait_sec is not None:
        raise HTTPException(status_code=429, detail=f"Too many failed login attempts. Try again in {wait_sec}s.")
    sess = runtime.auth.authenticate(username, password, remember=remember)
    if not sess:
        runtime.auth.record_login_failure(rate_key)
        raise HTTPException(status_code=401, detail="Invalid username or password")
    runtime.auth.clear_login_failures(rate_key)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=sess["token"],
        max_age=sess["max_age"],
        httponly=True,
        samesite="lax",
    )
    return {"ok": True, "user": {"user_id": sess["user_id"], "username": sess["username"], "role": sess["role"]}}


@app.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    runtime.auth.revoke_session(request.cookies.get(SESSION_COOKIE_NAME))
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


@app.get("/api/users")
async def list_users():
    return {"auth_enabled": runtime.auth.is_enabled(), "users": runtime.auth.list_users()}


@app.post("/api/users")
async def create_user_endpoint(payload: Dict[str, Any], response: Response):
    was_disabled = not runtime.auth.is_enabled()
    try:
        user = runtime.auth.create_user(
            username=str(payload.get("username") or ""),
            password=str(payload.get("password") or ""),
            role=str(payload.get("role") or "viewer"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Automatically sign in the creator when creating the very first Admin account so they don't get locked out
    if was_disabled:
        sess = runtime.auth.create_session_for_user(int(user["id"]), remember=True)
        if sess:
            response.set_cookie(
                key=SESSION_COOKIE_NAME,
                value=sess["token"],
                max_age=sess["max_age"],
                httponly=True,
                samesite="lax",
            )
    return {"ok": True, "user": user, "auth_enabled": runtime.auth.is_enabled()}


@app.put("/api/users/{user_id}")
async def update_user_endpoint(user_id: int, payload: Dict[str, Any]):
    try:
        user = runtime.auth.update_user(
            user_id=user_id,
            role=payload.get("role"),
            password=payload.get("password"),
        )
        return {"ok": True, "user": user}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/users/{user_id}")
async def delete_user_endpoint(user_id: int):
    try:
        runtime.auth.delete_user(user_id)
        return {"ok": True, "auth_enabled": runtime.auth.is_enabled()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/")
async def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache, must-revalidate"})


@app.get("/manifest.json")
async def serve_manifest():
    return FileResponse(str(STATIC_DIR / "manifest.json"), media_type="application/manifest+json")


@app.get("/favicon.ico")
async def serve_favicon():
    return FileResponse(str(STATIC_DIR / "icons" / "icon-192.png"), media_type="image/png")


@app.get("/sw.js")
async def serve_service_worker():
    return FileResponse(str(STATIC_DIR / "sw.js"), media_type="application/javascript")


@app.get("/api/health")
async def health_check():
    """Lightweight unauthenticated health endpoint for openicm-watchdog.service (works even with Login enabled)."""
    return {"ok": True, "version": __version__}


@app.get("/api/kpi-stats")
async def get_kpi_stats():
    """Return Today, 30-Day, All-Time, and Record stats for the 4 tappable Dashboard KPI Deep-Stats tiles."""
    settings = runtime.db.get_settings()
    tz_name = str(settings.get("system", {}).get("timezone") or "auto")
    today_str = resolve_local_now(tz_name).strftime("%Y-%m-%d")
    return runtime.db.get_kpi_deep_stats(today_str)


@app.get("/api/status")
async def get_status():
    return runtime.get_status_payload()


@app.websocket("/ws/live")
async def ws_live(websocket: WebSocket):
    if runtime.auth.is_enabled():
        sess = runtime.auth.get_session(websocket.cookies.get(SESSION_COOKIE_NAME))
        if not sess:
            await websocket.close(code=4401)
            return
    await websocket.accept()
    runtime.ws_clients.add(websocket)
    try:
        await websocket.send_json(runtime.get_status_payload())
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        runtime.ws_clients.discard(websocket)


# ---------- Manual Override & Inverter Controls ----------
@app.post("/api/control/override")
async def set_override(req: OverrideRequest):
    ov = runtime.automation.set_override(
        output_mode=req.output_mode,
        charger_mode=req.charger_mode,
        duration_minutes=req.duration_minutes,
        ac_charge_amps=req.ac_charge_amps,
        reason=req.reason,
    )
    decision = await _to_thread(runtime.automation.apply, runtime.driver, runtime.latest_telemetry)
    return {"ok": True, "override": ov.to_dict(), "decision": decision.to_dict()}


@app.delete("/api/control/override")
async def clear_override():
    runtime.automation.clear_override()
    decision = await _to_thread(runtime.automation.apply, runtime.driver, runtime.latest_telemetry)
    return {"ok": True, "decision": decision.to_dict()}


@app.post("/api/inverter/settings")
async def apply_inverter_settings(req: InverterControlRequest):
    results = []
    if req.output_priority is not None:
        ok, msg = await _to_thread(runtime.driver.set_output_priority, req.output_priority, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_OUTPUT_{req.output_priority}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "output_priority", "ok": ok, "message": msg})
    if req.charger_priority is not None:
        ok, msg = await _to_thread(runtime.driver.set_charger_priority, req.charger_priority, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_CHARGER_{req.charger_priority}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "charger_priority", "ok": ok, "message": msg})
    if req.max_ac_charge_amps is not None:
        ok, msg = await _to_thread(runtime.driver.set_max_ac_charge_amps, req.max_ac_charge_amps, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_AC_AMPS_{req.max_ac_charge_amps}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "max_ac_charge_amps", "ok": ok, "message": msg})
    if req.max_total_charge_amps is not None:
        ok, msg = await _to_thread(runtime.driver.set_max_total_charge_amps, req.max_total_charge_amps, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_TOTAL_AMPS_{req.max_total_charge_amps}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "max_total_charge_amps", "ok": ok, "message": msg})
    if req.bulk_voltage is not None:
        ok, msg = await _to_thread(runtime.driver.set_bulk_voltage, req.bulk_voltage, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_BULK_V_{req.bulk_voltage}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "bulk_voltage", "ok": ok, "message": msg})
    if req.float_voltage is not None:
        ok, msg = await _to_thread(runtime.driver.set_float_voltage, req.float_voltage, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_FLOAT_V_{req.float_voltage}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "float_voltage", "ok": ok, "message": msg})
    if req.back_to_grid_voltage is not None:
        ok, msg = await _to_thread(runtime.driver.set_back_to_grid_voltage, req.back_to_grid_voltage, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_BTG_V_{req.back_to_grid_voltage}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "back_to_grid_voltage", "ok": ok, "message": msg})
    if req.back_to_discharge_voltage is not None:
        ok, msg = await _to_thread(runtime.driver.set_back_to_discharge_voltage, req.back_to_discharge_voltage, req.inverter_id, req.role)
        runtime.db.log_command(f"MANUAL_BTD_V_{req.back_to_discharge_voltage}", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "back_to_discharge_voltage", "ok": ok, "message": msg})
    if req.overload_restart is not None or req.overtemp_restart is not None:
        ok, msg = await _to_thread(
            runtime.driver.set_auto_restart,
            req.overload_restart,
            req.overtemp_restart,
            req.inverter_id,
            req.role,
        )
        runtime.db.log_command("MANUAL_AUTO_RESTART", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "auto_restart", "ok": ok, "message": msg})
    if req.advanced_features:
        ok, msg = await _to_thread(
            runtime.driver.set_advanced_features,
            req.advanced_features,
            req.inverter_id,
            req.role,
        )
        runtime.db.log_command("MANUAL_ADV_FEATURES", msg, req.inverter_id or 0, "manual", ok)
        results.append({"setting": "advanced_features", "ok": ok, "message": msg})
    return {"ok": all(r["ok"] for r in results), "results": results}


@app.get("/api/hardware/catalog")
async def get_hardware_catalog():
    """Return all supported Protocol Families, Inverter Models, OEM Aliases & per-model capability flags."""
    return get_catalog_payload()


@app.post("/api/inverter/resync")
async def resync_inverter_settings(inverter_id: Optional[int] = Query(None)):
    """Force immediate fresh read of live inverter parameters (QPIRI/QFLAG/QMUCHGCR/QMCHGCR)."""
    ok, msg = await _to_thread(runtime.driver.resync_settings, inverter_id)
    tel = await _to_thread(runtime.driver.poll)
    runtime.latest_telemetry = tel
    return {"ok": ok, "message": msg, "telemetry": tel.to_dict()}


@app.post("/api/inverter/raw-command")
async def send_raw_inverter_command(payload: Dict[str, Any]):
    cmd = str(payload.get("command") or "").strip()
    inv_id = int(payload.get("inverter_id") or 1)
    if not cmd or len(cmd) > 32:
        raise HTTPException(status_code=400, detail="Provide a valid PI30 command (1-32 chars, e.g. QPIGS)")
    ok, resp = await _to_thread(runtime.driver.send_raw_command, cmd, inv_id)
    runtime.db.log_command(f"RAW_{cmd}", resp[:200], inv_id, "console", ok)
    return {"ok": ok, "inverter_id": inv_id, "command": cmd, "response": resp}


if DEV_MODE:
    @app.post("/api/simulator/alarm")
    async def inject_sim_alarm(req: SimAlarmRequest):
        if not isinstance(runtime.driver, SimulatorDriver):
            raise HTTPException(status_code=400, detail="Only available when Simulator driver is active")
        runtime.driver.inject_alarm(req.inverter_id, req.code, req.severity, req.description)
        return {"ok": True}

    @app.delete("/api/simulator/alarm")
    async def clear_sim_alarm():
        if not isinstance(runtime.driver, SimulatorDriver):
            raise HTTPException(status_code=400, detail="Only available when Simulator driver is active")
        runtime.driver.clear_alarms()
        return {"ok": True}


# ---------- 48-Slot Schedule & Tariffs ----------
@app.get("/api/schedule")
async def get_schedule():
    return {"slots": runtime.db.get_schedule()}


@app.put("/api/schedule")
async def put_schedule(payload: Dict[str, Any]):
    slots = payload.get("slots", [])
    updated = runtime.db.update_schedule(slots)
    runtime.automation._last_applied = None
    return {"ok": True, "slots": updated}


@app.get("/api/tariffs/rates")
async def get_tariff_rates():
    return {
        "current": runtime.db.get_current_tariff_rate(),
        "rates": runtime.db.get_tariff_rates(hours_back=2, hours_ahead=36),
        "presets": GENERIC_PRESETS,
        "last_refresh": runtime.last_tariff_refresh,
        "last_error": runtime.last_tariff_error,
    }


@app.post("/api/tariffs/refresh")
async def refresh_tariffs():
    try:
        return await runtime.refresh_tariffs(save=True)
    except Exception as exc:
        runtime.last_tariff_error = str(exc)
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/tariffs/test")
async def test_tariff_config(cfg: Dict[str, Any]):
    try:
        return await runtime.refresh_tariffs(custom_cfg=cfg, save=False)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------- History & Analytics ----------
@app.get("/api/history/trends")
async def get_history_trends(hours: int = Query(24, ge=1, le=168), date: Optional[str] = None):
    return {"items": runtime.db.get_trends(hours=hours, date_str=date)}


@app.get("/api/history/summary")
async def get_history_summary(
    period: str = Query("daily", pattern="^(daily|weekly|monthly|yearly)$"),
    days: int = Query(30, ge=1, le=3650),
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
):
    return runtime.db.get_history(period=period, days=days, start_date=start_date, end_date=end_date)


@app.get("/api/history/day/{record_date}")
async def get_history_day(record_date: str):
    return runtime.db.get_day_detail(record_date)


@app.get("/api/history/export.csv")
async def export_history_csv(start_date: Optional[str] = None, end_date: Optional[str] = None):
    data = runtime.db.get_history(period="daily", days=3650, start_date=start_date, end_date=end_date)
    buf = io.StringIO()
    cols = [
        "label", "grid_kwh", "load_kwh", "pv_kwh",
        "battery_charge_kwh", "battery_discharge_kwh", "grid_export_kwh",
        "max_pv_w", "max_load_w", "min_batt_v", "max_batt_v", "min_soc", "max_soc", "max_inv_temp",
    ]
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for row in data["items"]:
        writer.writerow(row)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=openicm_history.csv"},
    )


# ---------- Alarms & Logs ----------
@app.get("/api/alarms")
async def get_alarms(active_only: bool = False, limit: int = Query(100, ge=1, le=500)):
    return {"items": runtime.db.get_alarms(active_only=active_only, limit=limit)}


@app.post("/api/alarms/acknowledge")
async def acknowledge_alarms(inverter_id: Optional[int] = None):
    count = runtime.db.acknowledge_alarms(inverter_id=inverter_id)
    if runtime.latest_telemetry:
        for a in list(runtime.latest_telemetry.active_alarms):
            aid = int(a.get("inverter_id", 0))
            if inverter_id is None or aid == inverter_id:
                runtime.acknowledged_alarms.add((aid, str(a.get("code", ""))))
        runtime.latest_telemetry.active_alarms = [
            a for a in runtime.latest_telemetry.active_alarms
            if (int(a.get("inverter_id", 0)), str(a.get("code", ""))) not in runtime.acknowledged_alarms
        ]
    runtime.db.log_command(
        "ACK_ALARMS",
        f"Cleared {count} alarm(s) from dashboard & app view",
        inverter_id or 0,
        "manual",
        True,
    )
    return {"ok": True, "acknowledged": count}


@app.delete("/api/alarms/history")
async def clear_alarm_history():
    deleted = runtime.db.clear_alarm_history()
    runtime.db.log_command("CLEAR_ALARM_HISTORY", f"Cleared {deleted} resolved alarm(s) from history", 0, "manual", True)
    return {"ok": True, "deleted": deleted}


@app.post("/api/alarms/recheck")
async def recheck_alarms():
    runtime.acknowledged_alarms.clear()
    tel = await _to_thread(runtime.driver.poll)
    runtime.latest_telemetry = tel
    for inv in tel.inverters:
        runtime.db.sync_active_alarms(inv.inverter_id, [a.to_dict() for a in inv.alarms])
    return {"ok": True, "active_alarms": tel.active_alarms}


@app.post("/api/bms/soc-calibrate")
async def calibrate_bms_soc(payload: Dict[str, Any]):
    """Anchor the Coulomb-counter Battery SOC to a known percentage (default 100%)."""
    soc_pct = float(payload.get("soc_pct", 100.0))
    settings = runtime.db.get_settings()
    patch = runtime.soc_tracker.calibrate(soc_pct, settings)
    runtime.db.update_settings({"bms": patch})
    return {
        "ok": True,
        "soc_method": runtime.soc_tracker.get_status(runtime.db.get_settings(), runtime.latest_bms_bank),
    }


@app.post("/api/hardware/discover")
async def discover_hardware(auto_pin: bool = Query(False)):
    """Scan connected USB/serial ports for Voltronic inverters by QID serial number."""
    found = await _to_thread(runtime.driver.discover_inverters)
    if auto_pin and found:
        settings = runtime.db.get_settings()
        hw = settings.get("hardware", {})
        existing = hw.get("inverters", [])
        existing_by_sn = {str(i.get("serial_number") or "").strip(): i for i in existing if i.get("serial_number")}
        detected_model = next((item.get("guessed_model") for item in found if item.get("guessed_model")), None)
        model_spec = get_model_spec(detected_model) if detected_model else None

        new_invs = []
        used_names = set()
        for idx, item in enumerate(found):
            sn = item["serial_number"]
            item_model = item.get("guessed_model") or detected_model or hw.get("model") or "mks_5k"
            qmn_tag = f" ({item['qmn']})" if item.get("qmn") else f" (SN {sn[-4:]})"
            if sn in existing_by_sn:
                entry = dict(existing_by_sn[sn])
                entry["port"] = item["port"]
                entry["transport"] = item["transport"]
                entry["model"] = item_model
                cand_name = str(entry.get("name") or "").strip()
                if not cand_name or cand_name.lower() in used_names:
                    cand_name = f"Inverter {idx + 1}{qmn_tag}"
                entry["name"] = cand_name
                used_names.add(cand_name.lower())
                new_invs.append(entry)
            else:
                n = idx + 1
                cand_name = f"Inverter {n}{qmn_tag}"
                while cand_name.lower() in used_names:
                    n += 1
                    cand_name = f"Inverter {n}{qmn_tag}"
                used_names.add(cand_name.lower())
                new_invs.append(
                    {
                        "id": idx + 1,
                        "name": cand_name,
                        "role": "main",
                        "model": item_model,
                        "serial_number": sn,
                        "port": item["port"],
                        "baudrate": 2400,
                        "transport": item["transport"],
                    }
                )
        for i, entry in enumerate(new_invs):
            entry["id"] = i + 1
        hw_patch: Dict[str, Any] = {"inverters": new_invs}
        if detected_model and model_spec:
            hw_patch["model"] = detected_model
            hw_patch["driver"] = model_spec.get("family") or model_spec.get("driver") or hw.get("driver", "voltronic_pi30")
        runtime.db.update_settings({"hardware": hw_patch})
        runtime.reload_hardware_and_integrations()
        runtime.db.log_command(
            "DISCOVER_AUTOPIN",
            f"Auto-pinned {len(new_invs)} inverter(s)" + (f" · Model: {detected_model}" if detected_model else ""),
            0,
            "usb",
            True,
        )
        return {
            "ok": True,
            "discovered": found,
            "auto_pinned": True,
            "inverters": new_invs,
            "auto_model_id": detected_model,
            "auto_model_label": model_spec["label"] if model_spec else None,
        }
    return {"ok": True, "discovered": found, "auto_pinned": False}


@app.post("/api/hardware/usb-reset")
async def reset_hardware_usb(inverter_id: Optional[int] = Query(None)):
    """Trigger targeted Linux USBDEVFS_RESET + serial-number re-discovery."""
    ok, msg = await _to_thread(runtime.driver.recover_inverter, inverter_id)
    runtime.db.log_command("USB_RESET_RECOVER", msg, inverter_id or 0, "usb", ok)
    return {"ok": ok, "message": msg}


@app.get("/api/system/migration-status")
async def get_migration_status():
    backup_dir = DATA_DIR / "icm_autostart_backup"
    migrated_file = backup_dir / "migrated_at.txt"
    return {
        "platform": sys.platform,
        "is_linux": sys.platform.startswith("linux"),
        "has_backup": backup_dir.exists() and any(backup_dir.iterdir()) if backup_dir.exists() else False,
        "migrated_at": migrated_file.read_text().strip() if migrated_file.exists() else None,
    }


@app.post("/api/system/migrate-from-icm")
async def run_migrate_from_icm(payload: Dict[str, Any]):
    if not sys.platform.startswith("linux"):
        raise HTTPException(
            status_code=400,
            detail="Raspberry Pi startup migration runs on Linux/Raspberry Pi. On Windows, use the ICMSolar.db file uploader above.",
        )
    icm_dir = str(payload.get("icm_dir") or "").strip()
    script = BASE_DIR / "scripts" / "migrate_from_icm.sh"
    if not script.exists():
        raise HTTPException(status_code=500, detail="migrate_from_icm.sh not found")
    cmd = ["bash", str(script)]
    if icm_dir:
        cmd.append(icm_dir)
    proc = await _to_thread(
        subprocess.run,
        cmd,
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    runtime.db.log_command("MIGRATE_FROM_ICM", output[:400], 0, "system", proc.returncode == 0)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=output.strip() or "Migration script failed")
    return {"ok": True, "output": output.strip()}


@app.post("/api/system/revert-to-icm")
async def run_revert_to_icm():
    if not sys.platform.startswith("linux"):
        raise HTTPException(
            status_code=400,
            detail="Emergency Revert to Legacy ICM runs on the Raspberry Pi where ICM is installed.",
        )
    script = BASE_DIR / "scripts" / "revert_to_icm.sh"
    if not script.exists():
        raise HTTPException(status_code=500, detail="revert_to_icm.sh not found")
    proc = await _to_thread(
        subprocess.run,
        ["bash", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    runtime.db.log_command("REVERT_TO_ICM", output[:400], 0, "system", proc.returncode == 0)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=output.strip() or "Revert script failed")
    return {"ok": True, "output": output.strip()}


def _parse_tailscale_key_expiry(raw_expiry: str) -> Dict[str, Any]:
    """Parse Tailscale Self.KeyExpiry ISO-8601 timestamp into remaining days & expiry-disabled flag."""
    from datetime import datetime, timezone
    s = str(raw_expiry or "").strip()
    if not s or s.startswith("0001-01-01"):
        return {"key_expiry_disabled": True, "days_until_expiry": None, "key_expiry_date": ""}
    try:
        iso = s.replace("Z", "+00:00")
        # Python 3.8 fromisoformat handles up to 6 fractional digits; trim nanoseconds if present
        if "." in iso:
            head, rest = iso.split(".", 1)
            tz_idx = max(rest.find("+"), rest.find("-"))
            if tz_idx != -1:
                frac, tz_part = rest[:tz_idx], rest[tz_idx:]
                iso = f"{head}.{frac[:6]}{tz_part}"
            else:
                iso = f"{head}.{rest[:6]}"
        exp_dt = datetime.fromisoformat(iso)
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        now_utc = datetime.now(timezone.utc)
        delta_days = int((exp_dt - now_utc).total_seconds() // 86400)
        return {
            "key_expiry_disabled": False,
            "days_until_expiry": max(0, delta_days),
            "key_expiry_date": exp_dt.strftime("%Y-%m-%d"),
        }
    except Exception:
        return {"key_expiry_disabled": False, "days_until_expiry": None, "key_expiry_date": ""}


def _read_tailscale_status_sync() -> Dict[str, Any]:
    """Synchronously read Tailscale status & KeyExpiry on Linux/Raspberry Pi."""
    base = {
        "is_linux": sys.platform.startswith("linux"),
        "installed": False,
        "connected": False,
        "backend_state": "",
        "ip": "",
        "ips": [],
        "hostname": "",
        "auth_url": "",
        "key_expiry_disabled": False,
        "days_until_expiry": None,
        "key_expiry_date": "",
    }
    if not base["is_linux"] or not shutil.which("tailscale"):
        return base
    base["installed"] = True
    try:
        import json as _json
        proc = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        data = _json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
        backend = str(data.get("BackendState") or "")
        ips = data.get("TailscaleIPs") or []
        self_node = data.get("Self") or {}
        dns_name = str(self_node.get("DNSName") or "").rstrip(".")
        host_name = dns_name or str(self_node.get("HostName") or "")
        exp_info = _parse_tailscale_key_expiry(str(self_node.get("KeyExpiry") or ""))
        base.update({
            "connected": backend == "Running" and len(ips) > 0,
            "backend_state": backend,
            "ip": ips[0] if ips else "",
            "ips": ips,
            "hostname": host_name,
            "auth_url": str(data.get("AuthURL") or ""),
            **exp_info,
        })
        return base
    except Exception as exc:
        base["error"] = str(exc)
        return base


@app.get("/api/system/tailscale/status")
async def tailscale_status():
    """Check whether Tailscale is installed, connected, and when its key expires."""
    st = await _to_thread(_read_tailscale_status_sync)
    runtime._ts_expiry_cache = st
    runtime._ts_expiry_ts = time.monotonic()
    return st


@app.post("/api/system/tailscale/install")
async def tailscale_install():
    """Install official Tailscale package on Raspberry Pi / Linux and grant non-root operator access."""
    if not sys.platform.startswith("linux"):
        raise HTTPException(status_code=400, detail="Tailscale installer is only available on Linux/Raspberry Pi")
    try:
        user = os.environ.get("USER") or "pi"
        proc = await _to_thread(
            subprocess.run,
            [
                "bash", "-c",
                f"curl -fsSL https://tailscale.com/install.sh | sudo sh && sudo tailscale set --operator={user} || true",
            ],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 and not shutil.which("tailscale"):
            raise RuntimeError((proc.stderr or proc.stdout or "Install failed")[-400:])
        return {"ok": True, "message": "Tailscale installed! Click Connect to Tailscale to sign in."}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Tailscale install failed: {exc}")


@app.post("/api/system/tailscale/up")
async def tailscale_up():
    """Start Tailscale authentication and return the official login.tailscale.com URL."""
    if not sys.platform.startswith("linux") or not shutil.which("tailscale"):
        raise HTTPException(status_code=400, detail="Tailscale is not installed on this device")
    try:
        import re as _re
        user = os.environ.get("USER") or "pi"
        proc = await _to_thread(
            subprocess.run,
            [
                "bash", "-c",
                f"sudo -n tailscale set --operator={user} 2>/dev/null || true; "
                "timeout 6 sudo -n tailscale up --timeout=5s 2>&1 || timeout 6 tailscale up --timeout=5s 2>&1 || true",
            ],
            capture_output=True,
            text=True,
            timeout=14,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        m = _re.search(r"https://login\.tailscale\.com/\S+", out)
        auth_url = m.group(0) if m else ""
        st = await tailscale_status()
        if not auth_url and st.get("auth_url"):
            auth_url = st["auth_url"]
        return {"ok": True, "auth_url": auth_url, "status": st}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Tailscale connect error: {exc}")


@app.post("/api/system/tailscale/down")
async def tailscale_down():
    """Pause/disconnect Tailscale remote access cleanly."""
    if not sys.platform.startswith("linux") or not shutil.which("tailscale"):
        raise HTTPException(status_code=400, detail="Tailscale is not installed on this device")
    try:
        await _to_thread(
            subprocess.run,
            ["bash", "-c", "sudo -n tailscale down 2>&1 || tailscale down 2>&1 || true"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        st = await tailscale_status()
        return {"ok": True, "status": st}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Tailscale disconnect error: {exc}")


@app.get("/api/system/update-status")
async def get_update_status():
    info = await _to_thread(inspect_staging_dir)
    info["version"] = __version__
    return info


@app.post("/api/system/apply-update")
async def apply_staged_update():
    try:
        res = await _to_thread(apply_update_from_dir)
        runtime.db.log_command("SELF_UPDATE", f"Updated {res['updated']}", 0, "system", True)
        restarting = schedule_service_restart()
        res["restarting"] = restarting
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/bms/ble-scan")
async def scan_ble_bms(timeout: float = Query(6.0, ge=2.0, le=12.0)):
    """Scan nearby Bluetooth Low Energy (BLE) BMS packs using the serialized shared BLE loop."""
    try:
        ble_adapter = str(runtime.db.get_settings().get("bms", {}).get("ble_adapter") or "").strip() or None
        devices = await _to_thread(scan_ble_bms_devices_sync, timeout, ble_adapter)
        return {"ok": True, "bleak_available": BLEAK_AVAILABLE, "devices": devices}
    except Exception as exc:
        err_lines = str(exc).splitlines()
        msg = (err_lines[0] if err_lines else type(exc).__name__)
        raise HTTPException(status_code=400, detail=msg)


@app.post("/api/bms/ble-pause")
async def pause_ble_bms(minutes: int = Query(5, ge=1, le=60)):
    """Pause Bluetooth BMS polling for N minutes so the user can connect with their phone BMS app."""
    for _, _, drv in runtime.bms_drivers:
        if isinstance(drv, BluetoothBMSDriver):
            drv.pause(minutes * 60.0)
    return {"ok": True, "ble_status": runtime.get_ble_status()}


@app.post("/api/bms/ble-resume")
async def resume_ble_bms():
    """Immediately resume Bluetooth BMS polling."""
    for _, _, drv in runtime.bms_drivers:
        if isinstance(drv, BluetoothBMSDriver):
            drv.resume()
    return {"ok": True, "ble_status": runtime.get_ble_status()}


@app.get("/api/system/github-update")
async def check_github_update_now(repo: Optional[str] = Query(None)):
    """Check GitHub Releases API for a newer version of OpenICM."""
    settings = runtime.db.get_settings()
    target_repo = (repo or settings.get("system", {}).get("github_repo") or "Icereturns/OpenICM").strip()
    try:
        info = await _to_thread(check_github_release, target_repo, __version__)
        if info.get("ok"):
            runtime.latest_github_update = info
        return info
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"GitHub update check failed: {exc}")


@app.post("/api/system/github-update/apply")
async def apply_github_update_now(payload: Optional[Dict[str, Any]] = None):
    """Download the latest OpenICM release .zip from GitHub and apply it safely (preserving data/)."""
    settings = runtime.db.get_settings()
    repo = str((payload or {}).get("repo") or settings.get("system", {}).get("github_repo") or "Icereturns/OpenICM").strip()
    try:
        info = await _to_thread(check_github_release, repo, __version__)
        if not info.get("ok") or not info.get("download_url"):
            raise ValueError(info.get("error") or "No downloadable release archive found on GitHub")
        zip_bytes = await _to_thread(download_github_release_zip, info["download_url"], __version__)
        stage = await _to_thread(extract_zip_to_staging, zip_bytes)
        if not stage.get("ready"):
            raise ValueError("Downloaded GitHub archive did not contain valid OpenICM update files")
        res = await _to_thread(apply_update_from_dir)
        runtime.db.log_command(
            "SELF_UPDATE_GITHUB",
            f"Updated to {info.get('tag_name')} from {repo} ({res['updated']})",
            0,
            "system",
            True,
        )
        res["restarting"] = schedule_service_restart()
        res["tag_name"] = info.get("tag_name")
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/system/upload-update-zip")
async def upload_update_zip(file: UploadFile = File(...)):
    content = await file.read()
    try:
        info = await _to_thread(extract_zip_to_staging, content)
        if not info["ready"]:
            raise ValueError("Zip file did not contain an 'openicm/' folder or valid OpenICM update files.")
        res = await _to_thread(apply_update_from_dir)
        runtime.db.log_command("SELF_UPDATE_ZIP", f"Updated {res['updated']} from {file.filename}", 0, "system", True)
        restarting = schedule_service_restart()
        res["restarting"] = restarting
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/logs")
async def get_logs(limit: int = Query(100, ge=1, le=500)):
    return {"items": runtime.db.get_command_logs(limit=limit)}


# ---------- Settings & ICM Migration ----------
@app.get("/api/settings")
async def get_settings():
    return runtime.db.get_settings()


@app.put("/api/settings")
async def put_settings(patch: Dict[str, Any]):
    prev = runtime.db.get_settings()
    updated = runtime.db.update_settings(patch)
    if (
        prev.get("hardware") != updated.get("hardware")
        or prev.get("bms") != updated.get("bms")
        or prev.get("integrations") != updated.get("integrations")
    ):
        runtime.reload_hardware_and_integrations()
    runtime.automation._last_applied = None
    return {"ok": True, "settings": updated}


@app.post("/api/import/icm-db")
async def upload_icm_db(file: UploadFile = File(...), wipe: bool = Query(False)):
    suffix = Path(file.filename or "ICMSolar.db").suffix or ".db"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        content = await file.read()
        tmp.write(content)
        tmp_path = Path(tmp.name)
    try:
        stats = await _to_thread(import_icm_database, tmp_path, runtime.db, wipe)
        runtime.db.log_command("IMPORT_ICM_DB", f"Imported {stats} (wipe={wipe})", source="migration", success=True)
        return {"ok": True, "stats": stats}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Import failed: {exc}")
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


@app.post("/api/import/icm-ini")
async def upload_icm_ini(
    grid_times: Optional[UploadFile] = File(default=None),
    ac_charge: Optional[UploadFile] = File(default=None),
):
    gt_path = None
    ac_path = None
    try:
        if grid_times is not None:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".ini") as f1:
                f1.write(await grid_times.read())
                gt_path = Path(f1.name)
        if ac_charge is not None:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".ini") as f2:
                f2.write(await ac_charge.read())
                ac_path = Path(f2.name)
        count = await _to_thread(import_icm_schedule_inis, runtime.db, gt_path, ac_path)
        runtime.db.log_command("IMPORT_ICM_INI", f"Imported {count} half-hour slots", source="migration", success=True)
        return {"ok": True, "slots_imported": count, "slots": runtime.db.get_schedule()}
    finally:
        for p in (gt_path, ac_path):
            if p:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
