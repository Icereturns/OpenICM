from openicm.soc_tracker import BatterySocTracker


def test_soc_tracker_coulomb_and_hybrid_and_rs485():
    tracker = BatterySocTracker()
    settings = {
        "system": {"battery_nominal_v": 48, "battery_capacity_ah": 200},
        "bms": {
            "soc_mode": "coulomb",
            "coulomb_capacity_ah": 200.0,
            "coulomb_auto_hybrid": True,
            "coulomb_charge_efficiency": 1.0,
        },
    }
    # Calibrate to 100% full (200 Ah)
    tracker.calibrate(100.0, settings)
    # Seed initial timestamp at t=100
    soc0, _ = tracker.update(settings, battery_voltage=54.0, battery_amps=-50.0, inverter_soc=90.0, bms_bank=None, now_mono=100.0)
    assert soc0 == 100.0

    # Discharge at -50 A for 180 seconds (2.5 Ah -> 197.5 / 200 = 98.8%)
    soc1, _ = tracker.update(settings, battery_voltage=52.5, battery_amps=-50.0, inverter_soc=80.0, bms_bank=None, now_mono=280.0)
    assert abs(soc1 - 98.8) <= 0.2

    # Charge at +50 A for 180 seconds (+2.5 Ah -> back to 100.0%)
    soc2, _ = tracker.update(settings, battery_voltage=54.2, battery_amps=50.0, inverter_soc=85.0, bms_bank=None, now_mono=460.0)
    assert soc2 == 100.0

    # Switch to RS485 mode with online BMS
    settings["bms"]["soc_mode"] = "rs485"
    soc3, _ = tracker.update(
        settings,
        battery_voltage=53.0,
        battery_amps=-10.0,
        inverter_soc=70.0,
        bms_bank={"connected_count": 2, "total_packs": 2, "weighted_soc": 84.3},
        now_mono=470.0,
    )
    assert soc3 == 84.3

    # Switch to Voltage mode
    settings["bms"]["soc_mode"] = "voltage"
    soc4, _ = tracker.update(settings, battery_voltage=51.2, battery_amps=-5.0, inverter_soc=62.0, bms_bank=None, now_mono=480.0)
    assert soc4 == 62.0
    st = tracker.get_status(settings, None)
    assert st["min_v_seen"] == 51.2
    assert st["max_v_seen"] == 54.2
    assert st["min_a_seen"] == -50.0
    assert st["max_a_seen"] == 50.0
    assert st["waiting_for_cycle"] is False


def test_soc_tracker_waiting_for_cycle_when_ah_unknown():
    tracker = BatterySocTracker()
    settings = {
        "system": {"battery_nominal_v": 48},
        "bms": {
            "soc_mode": "coulomb",
            "coulomb_capacity_ah": 0.0,
            "coulomb_auto_hybrid": True,
        },
    }
    tracker.update(settings, battery_voltage=52.0, battery_amps=-20.0, inverter_soc=50.0, bms_bank=None, now_mono=10.0)
    st = tracker.get_status(settings, None)
    assert st["mode"] == "coulomb"
    assert st["waiting_for_cycle"] is True
    # Once user enters Ah capacity, waiting_for_cycle clears immediately
    settings["bms"]["coulomb_capacity_ah"] = 400.0
    st2 = tracker.get_status(settings, None)
    assert st2["waiting_for_cycle"] is False


def test_soc_tracker_chemistry_profiles():
    from openicm.soc_tracker import get_chemistry_profile

    assert get_chemistry_profile("lifepo4")["charge_efficiency"] == 0.98
    assert get_chemistry_profile("nmc")["charge_efficiency"] == 0.985
    assert get_chemistry_profile("lead_acid")["charge_efficiency"] == 0.88


def test_soc_tracker_learns_from_inverter_btb_btg_even_with_day1_guide():
    tracker = BatterySocTracker()
    settings = {
        "system": {"battery_nominal_v": 48},
        "bms": {
            "soc_mode": "coulomb",
            "coulomb_capacity_ah": 400.0,  # Day-1 manufacturer guide
            "coulomb_auto_hybrid": True,
        },
    }
    # Start near top (54.0V Back-to-Battery), tapering charge -> anchors full
    tracker.update(
        settings, battery_voltage=54.0, battery_amps=1.0, inverter_soc=95.0,
        bms_bank=None, now_mono=0.0, back_to_battery_v=54.0, back_to_grid_v=48.0,
    )
    st0 = tracker.get_status(settings, None)
    assert st0["is_learning"] is True
    assert st0["effective_capacity_ah"] == 400.0

    # Discharge 300 Ah total in 100s steps (at 108 A -> 3 Ah per 100s) down to Back-to-Grid 48.0V
    t = 0.0
    for step in range(100):
        t += 100.0
        v = 51.5 if step < 99 else 48.0
        tracker.update(
            settings, battery_voltage=v, battery_amps=-108.0, inverter_soc=20.0,
            bms_bank=None, now_mono=t, back_to_battery_v=54.0, back_to_grid_v=48.0,
        )

    st1 = tracker.get_status(settings, None)
    assert st1["is_learning"] is False
    assert 295.0 <= st1["learned_capacity_ah"] <= 305.0
    # Learned usable Ah now replaces the Day-1 400 Ah manufacturer guide
    assert st1["effective_capacity_ah"] == st1["learned_capacity_ah"]
    assert st1["anchor_full_v"] == 54.0
    assert st1["anchor_empty_v"] == 48.0
