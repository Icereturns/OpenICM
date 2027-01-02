from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("OPENICM_DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.environ.get("OPENICM_DB_PATH", str(DATA_DIR / "openicm.db")))
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEV_MODE = os.environ.get("OPENICM_DEV_MODE", "0").strip().lower() in ("1", "true", "yes")

DEFAULT_SETTINGS = {
    "system": {
        "site_name": "My Solar System",
        "timezone": "auto",  # "auto" (OS timezone with automatic DST) or IANA name e.g. "Europe/London"
        "language": "en",  # UI language code (30 supported languages)
        "temp_unit": "C",  # "C" (Celsius) or "F" (Fahrenheit)
        "energy_unit": "kwh",  # "kwh" (Kilowatt-Hours) or "ah" (Amp-Hours)
        "github_repo": "Icereturns/OpenICM",  # Repository checked for One-Click OTA updates
        "currency_symbol": "£",
        "tariff_unit": "p/kWh",
        "pv_capacity_w": 6000,
        "battery_capacity_ah": 0,
        "battery_nominal_v": 48,
        "default_flat_rate_pence": 24.5,
        "poll_interval_sec": 3,
        "trend_log_interval_sec": 15,
        "trend_retention_days": 0,  # 0 = Keep Forever (auto-trim oldest 15s trends only if < 500 MB free)
    },
    "hardware": {
        "driver": "voltronic_pi30",  # "voltronic_pi30" | "voltronic_pi30max" | "voltronic_pi18" | "voltronic_pi17" | "voltronic_pi16"
        "model": "mks_5k",  # Selected model ID from openicm.drivers.models.INVERTER_MODELS
        "inverters": [
            {
                "id": 1,
                "name": "Inverter 1",
                "role": "main",
                "serial_number": "",
                "port": "/dev/ttyUSB0",
                "baudrate": 2400,
                "transport": "serial",  # "serial" | "hidraw"
            },
        ],
        "usb_watchdog_enabled": True,
        "usb_watchdog_max_failures": 20,
        "single_usb_parallel": False,  # Opt-in: read parallel siblings via 1 USB cable (Pi Zero)
    },
    "bms": {
        "use_as_primary_soc": True,
        "soc_mode": "coulomb",  # "voltage" | "coulomb" (default) | "rs485"
        "coulomb_chemistry": "lifepo4",  # "lifepo4" | "nmc" | "lead_acid"
        "coulomb_capacity_ah": 0.0,  # 0 = waiting for full charge/discharge cycle (auto/hybrid) or enter Ah
        "coulomb_auto_hybrid": True,
        "coulomb_remaining_ah": None,
        "coulomb_learned_capacity_ah": 0.0,
        "coulomb_min_v_seen": None,
        "coulomb_max_v_seen": None,
        "coulomb_min_a_seen": None,
        "coulomb_max_a_seen": None,
        "coulomb_charge_efficiency": 0.96,
        "ble_adapter": "",  # "" = system default (hci0), or explicit adapter like "hci1" (USB dongle)
        "packs": [],
    },
    "automation": {
        "enabled": True,
        "use_time_schedule": True,
        "use_dynamic_tariff": False,
        "tariff_price_threshold_pence": 12.0,
        "tariff_plunge_threshold_pence": 0.0,
        "tariff_plunge_charge_amps": 80,
        "tariff_cheap_charge_amps": 60,
        "tariff_cheapest_n_slots": 0,  # 0 = disabled, >0 = pick cheapest N half-hour slots/day
        "use_soc_guard": False,
        "soc_to_grid": 25,
        "soc_to_solar": 45,
        "soc_stop_ac_charge": 95,
        "fallback_to_schedule": True,
    },
    "tariff": {
        "provider": "none",  # "none" | "octopus" | "generic_json"
        "refresh_minutes": 30,
        "octopus": {
            "mode": "public",  # "public" | "account"
            "product_code": "AGILE-24-10-01",
            "tariff_code": "E-1R-AGILE-24-10-01-C",
            "account_number": "",
            "api_key": "",
        },
        "generic_json": {
            "preset": "custom",
            "url": "",
            "method": "GET",
            "auth_type": "none",  # "none" | "bearer" | "basic" | "header"
            "auth_header_name": "X-API-Key",
            "api_key": "",
            "items_path": "results",
            "start_field": "valid_from",
            "end_field": "valid_to",
            "price_field": "value_inc_vat",
            "price_multiplier": 1.0,
        },
    },
    "integrations": {
        "mqtt": {
            "enabled": False,
            "host": "127.0.0.1",
            "port": 1883,
            "username": "",
            "password": "",
            "base_topic": "openicm",
            "icm_compat_topics": False,
            "ha_discovery": True,
            "publish_interval_sec": 5,
        },
        "emoncms": {
            "enabled": False,
            "url": "http://localhost/emoncms",
            "api_key": "",
            "node": "OpenICM",
            "interval_sec": 10,
        },
    },
    "ui": {
        "kiosk_mode": False,
        "thresholds": {
            "grid_w_warn": 10000,
            "grid_w_crit": 15000,
            "load_w_warn": 8000,
            "load_w_crit": 14000,
            "batt_v_low": 49.0,
            "batt_v_ok": 51.5,
            "soc_low": 25,
            "soc_warn": 40,
        },
    },
}
