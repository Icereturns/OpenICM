from __future__ import annotations

from datetime import datetime, timezone

from openicm.automation import AutomationEngine
from openicm.database import Database
from openicm.drivers.simulator import SimulatorDriver
from openicm.tariffs.generic_json import GenericJSONTariffProvider
from openicm.tariffs.octopus import extract_product_from_tariff


def test_extract_octopus_product():
    assert extract_product_from_tariff("E-1R-AGILE-24-10-01-C") == "AGILE-24-10-01"
    assert extract_product_from_tariff("E-1R-GO-VAR-22-10-14-A") == "GO-VAR-22-10-14"


def test_generic_json_provider_parsing():
    cfg = {
        "items_path": "data.prices",
        "start_field": "startTime",
        "end_field": "endTime",
        "price_field": "perKwh",
        "price_multiplier": 100.0,
    }
    provider = GenericJSONTariffProvider(cfg)
    payload = {
        "data": {
            "prices": [
                {"startTime": "2026-12-25T16:00:00Z", "endTime": "2026-12-25T16:30:00Z", "perKwh": 0.085},
                {"startTime": "2026-12-25T16:30:00Z", "endTime": "2026-12-25T17:00:00Z", "perKwh": -0.02},
            ]
        }
    }
    rates = provider.parse_payload(payload)
    assert len(rates) == 2
    assert rates[0].unit_rate_pence == 8.5
    assert rates[1].unit_rate_pence == -2.0


def test_automation_dynamic_tariff_and_fallback(tmp_path):
    db = Database(tmp_path / "test.db")
    db.update_settings(
        {
            "automation": {
                "enabled": True,
                "use_dynamic_tariff": True,
                "tariff_price_threshold_pence": 10.0,
                "tariff_plunge_threshold_pence": 0.0,
                "tariff_cheap_charge_amps": 60,
                "tariff_plunge_charge_amps": 80,
                "fallback_to_schedule": True,
            }
        }
    )
    today_d = datetime.now(timezone.utc).date()
    ds = today_d.isoformat()
    db.save_tariff_rates(
        [
            {"valid_from": f"{ds}T16:00:00Z", "valid_to": f"{ds}T16:30:00Z", "unit_rate_pence": 7.5},
            {"valid_from": f"{ds}T16:30:00Z", "valid_to": f"{ds}T17:00:00Z", "unit_rate_pence": -3.0},
            {"valid_from": f"{ds}T17:00:00Z", "valid_to": f"{ds}T17:30:00Z", "unit_rate_pence": 32.0},
        ],
        provider="octopus",
        tariff_code="AGILE",
    )

    eng = AutomationEngine(db)
    sim = SimulatorDriver()
    tel = sim.poll()

    # Cheap slot -> GRID + UTILITY_AND_SOLAR + 60A
    d_cheap = eng.evaluate(
        tel,
        now_local=datetime(today_d.year, today_d.month, today_d.day, 16, 10),
        now_utc=datetime(today_d.year, today_d.month, today_d.day, 16, 10, tzinfo=timezone.utc),
    )
    assert d_cheap.output_mode == "GRID"
    assert d_cheap.charger_mode == "UTILITY_AND_SOLAR"
    assert d_cheap.ac_charge_amps == 60
    assert d_cheap.source == "tariff_cheap"

    # Plunge/negative slot -> GRID + UTILITY_AND_SOLAR + 80A
    d_plunge = eng.evaluate(
        tel,
        now_local=datetime(today_d.year, today_d.month, today_d.day, 16, 40),
        now_utc=datetime(today_d.year, today_d.month, today_d.day, 16, 40, tzinfo=timezone.utc),
    )
    assert d_plunge.output_mode == "GRID"
    assert d_plunge.ac_charge_amps == 80
    assert d_plunge.source == "tariff_plunge"

    # Expensive slot -> SBU + SOLAR_ONLY
    d_exp = eng.evaluate(
        tel,
        now_local=datetime(today_d.year, today_d.month, today_d.day, 17, 10),
        now_utc=datetime(today_d.year, today_d.month, today_d.day, 17, 10, tzinfo=timezone.utc),
    )
    assert d_exp.output_mode == "SBU"
    assert d_exp.charger_mode == "SOLAR_ONLY"
    assert d_exp.source == "tariff_expensive"

    # Missing tariff slot -> falls back to 48-slot static schedule
    d_fb = eng.evaluate(
        tel,
        now_local=datetime(today_d.year, today_d.month, today_d.day, 2, 15),
        now_utc=datetime(today_d.year, today_d.month, today_d.day, 2, 15, tzinfo=timezone.utc),
    )
    assert d_fb.source == "schedule"
    assert d_fb.output_mode == "GRID"  # default 00:00-06:00 is Grid
