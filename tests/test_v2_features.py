"""Unit tests for OpenICM v2.0.0 features: Modbus RTU, Deye/Growatt drivers, Auth rate-limiting, DB per-inverter kWh & temp cleanup."""

import struct
from pathlib import Path

from openicm.auth import AuthManager
from openicm.database import Database
from openicm.drivers.modbus_rtu import (
    modbus_crc16,
    build_read_registers_frame,
    build_write_single_register_frame,
    parse_read_registers_response,
)
from openicm.drivers.deye_modbus import decode_deye_serial, decode_deye_live_block
from openicm.drivers.growatt_modbus import decode_growatt_serial, decode_growatt_spf_input_regs
from openicm.soc_tracker import BatterySocTracker


def test_modbus_rtu_crc_and_frames():
    frame = build_read_registers_frame(1, 0x03, 0x0003, 5)
    assert len(frame) == 8
    body, crc_lo, crc_hi = frame[:6], frame[6], frame[7]
    calc = modbus_crc16(body)
    assert (crc_lo | (crc_hi << 8)) == calc

    # Build a valid 2-register response for slave 1, func 0x03: values [1234, 5678]
    resp_body = struct.pack(">BBBHH", 1, 0x03, 4, 1234, 5678)
    resp_crc = modbus_crc16(resp_body)
    resp = resp_body + struct.pack("<H", resp_crc)
    regs = parse_read_registers_response(resp, 1, 0x03, 2)
    assert regs == [1234, 5678]

    # Corrupted CRC must return None
    bad_resp = resp[:-1] + bytes([resp[-1] ^ 0xFF])
    assert parse_read_registers_response(bad_resp, 1, 0x03, 2) is None

    wframe = build_write_single_register_frame(1, 0x0090, 2)
    assert len(wframe) == 8
    assert wframe[1] == 0x06


def test_deye_modbus_decoders():
    # Encode 10-char ASCII serial "2301123456" into 5 big-endian 16-bit registers
    sn_bytes = b"2301123456"
    sn_regs = list(struct.unpack(">5H", sn_bytes))
    assert decode_deye_serial(sn_regs) == "2301123456"

    # regs_batt (182..191): 10 registers
    regs_batt = [0] * 10
    regs_batt[0] = 1250          # 182: batt_temp = (1250 - 1000) / 10 = 25.0C
    regs_batt[1] = 5320          # 183: batt_v = 53.20V
    regs_batt[2] = 78            # 184: soc = 78%
    regs_batt[4] = 2400          # 186: pv1_w = 2400W
    regs_batt[5] = 1100          # 187: pv2_w = 1100W
    regs_batt[8] = 65536 - 500   # 190: signed -500W (charging 500W in Deye sign convention)
    regs_batt[9] = 65536 - 950   # 191: signed -9.5A

    # regs_power (166..179): 14 registers
    regs_power = [0] * 14
    regs_power[0] = 2315         # 166: grid_v = 231.5V
    regs_power[3] = 1200         # 169: grid_w = 1200W
    regs_power[12] = 1800        # 178: load_w = 1800W
    regs_power[13] = 5000        # 179: grid_hz = 50.00Hz

    parsed = decode_deye_live_block(regs_batt, regs_power)
    assert parsed["grid_voltage"] == 231.5
    assert parsed["grid_watts"] == 1200.0
    assert parsed["ac_output_active_w"] == 1800.0
    assert parsed["battery_voltage"] == 53.2
    assert parsed["battery_soc"] == 78.0
    assert parsed["pv1_watts"] == 2400.0
    assert parsed["pv2_watts"] == 1100.0
    assert parsed["battery_charge_amps"] == 9.5
    assert parsed["battery_discharge_amps"] == 0.0


def test_growatt_modbus_decoders():
    sn_bytes = b"GW50001234"
    sn_regs = list(struct.unpack(">5H", sn_bytes))
    assert decode_growatt_serial(sn_regs) == "GW50001234"

    regs = [0] * 45
    regs[0] = 1       # PV/Normal mode
    regs[1] = 3205    # PV1 V = 320.5V
    regs[2] = 2900    # PV2 V = 290.0V
    regs[4] = 15000   # PV1 W low = 1500.0W
    regs[6] = 10000   # PV2 W low = 1000.0W
    regs[10] = 22000  # Load W low = 2200.0W
    regs[17] = 5280   # Battery V = 52.80V
    regs[18] = 84     # Battery SOC = 84%
    regs[20] = 2305   # Grid V = 230.5V
    regs[21] = 5000   # Grid Hz = 50.00Hz
    regs[22] = 2300   # Output V = 230.0V
    regs[23] = 5000   # Output Hz = 50.00Hz
    regs[25] = 420    # Heatsink temp = 42.0C
    regs[27] = 440    # Load % = 44.0%

    parsed = decode_growatt_spf_input_regs(regs)
    assert parsed["pv1_voltage"] == 320.5
    assert parsed["pv1_watts"] == 1500.0
    assert parsed["pv2_watts"] == 1000.0
    assert parsed["ac_output_active_w"] == 2200.0
    assert parsed["battery_voltage"] == 52.8
    assert parsed["battery_soc"] == 84.0
    assert parsed["heatsink_temp_c"] == 42.0
    assert parsed["load_percent"] == 44.0


def test_auth_login_rate_limiting(tmp_path: Path):
    mgr = AuthManager(tmp_path / "users.db")
    ip = "10.0.0.42"
    assert mgr.check_rate_limit(ip) is None

    for _ in range(5):
        mgr.record_login_failure(ip)

    retry = mgr.check_rate_limit(ip)
    assert retry is not None and retry > 0

    mgr.clear_login_failures(ip)
    assert mgr.check_rate_limit(ip) is None


def test_database_per_inv_kwh_and_temp_cleanup(tmp_path: Path):
    db_path = tmp_path / "test_v2.db"
    db = Database(db_path)

    # Record 12 x 5-minute samples (1 hour total, respecting the 300s dt clamp)
    for m in range(12):
        db.record_trend_sample(
            f"2026-12-30 12:{m * 5:02d}:00",
            pv_w=1500.0,
            load_w=900.0,
            grid_w=0.0,
            battery_w=600.0,
            battery_v=52.0,
            battery_a=11.5,
            battery_soc=80.0,
            grid_v=230.0,
            inv_temp=38.0,
            inverter_mode="Battery",
            dt_seconds=300.0,
            inv_pv_w={"1": 1000.0, "2": 500.0},
            inv_load_w={"1": 600.0, "2": 300.0},
        )

    stats = db.get_kpi_deep_stats("2026-12-30")
    assert stats["per_inv_today_pv_kwh"]["1"] == 1.0
    assert stats["per_inv_today_pv_kwh"]["2"] == 0.5
    assert stats["per_inv_30d_pv_kwh"]["1"] == 1.0
    assert stats["per_inv_today_load_kwh"]["1"] == 0.6
    assert stats["per_inv_today_load_kwh"]["2"] == 0.3

    today_sum = db.get_today_solar_summary("2026-12-30")
    assert today_sum["pv_kwh"] == 1.5
    assert today_sum["load_kwh"] == 0.9

    # Inject an erroneous historical >70C battery temp spike (e.g. 84.5C) and verify re-init cleans it
    conn = db._connect()
    conn.execute("UPDATE daily_totals SET max_batt_temp = 84.5 WHERE record_date = '2026-12-30'")
    conn.commit()
    conn.close()

    db2 = Database(db_path)
    conn2 = db2._connect()
    row = conn2.execute("SELECT max_batt_temp FROM daily_totals WHERE record_date = '2026-12-30'").fetchone()
    conn2.close()
    assert row["max_batt_temp"] is None


def test_tailscale_key_expiry_parser():
    from openicm.main import _parse_tailscale_key_expiry

    # Disabled expiry (zero-value Go timestamp)
    dis = _parse_tailscale_key_expiry("0001-01-01T00:00:00Z")
    assert dis["key_expiry_disabled"] is True
    assert dis["days_until_expiry"] is None

    # Future date with nanoseconds
    fut = _parse_tailscale_key_expiry("2099-06-15T12:00:00.123456789Z")
    assert fut["key_expiry_disabled"] is False
    assert fut["days_until_expiry"] is not None and fut["days_until_expiry"] > 100
    assert fut["key_expiry_date"] == "2099-06-15"


def test_tailscale_status_sync_on_linux_sim(monkeypatch):
    import openicm.main as m

    monkeypatch.setattr(m.sys, "platform", "linux")
    monkeypatch.setattr(m.shutil, "which", lambda _cmd: None)
    st = m._read_tailscale_status_sync()
    assert st["is_linux"] is True
    assert st["installed"] is False
    assert st["connected"] is False


def test_database_safe_trend_pruning_preserves_daily_totals(tmp_path: Path):
    db = Database(tmp_path / "prune_test.db")
    # Insert one very old trend sample (2020) and one recent (2099)
    db.record_trend_sample(
        "2020-01-15 12:00:00",
        pv_w=1000.0, load_w=500.0, grid_w=0.0, battery_w=500.0,
        battery_v=52.0, battery_a=9.6, battery_soc=80.0, inverter_mode="Battery", dt_seconds=300.0,
    )
    db.record_trend_sample(
        "2099-01-15 12:00:00",
        pv_w=1000.0, load_w=500.0, grid_w=0.0, battery_w=500.0,
        battery_v=52.0, battery_a=9.6, battery_soc=80.0, inverter_mode="Battery", dt_seconds=300.0,
    )

    deleted = db.prune_old_trends(older_than_days=90)
    assert deleted == 1
    assert db.get_db_size_mb() > 0.0

    # Daily totals for 2020-01-15 must STILL be preserved!
    conn = db._connect()
    daily_row = conn.execute("SELECT pv_kwh FROM daily_totals WHERE record_date = '2020-01-15'").fetchone()
    rem_trends = conn.execute("SELECT COUNT(*) FROM trend_samples").fetchone()[0]
    conn.close()
    assert daily_row is not None and daily_row["pv_kwh"] > 0
    assert rem_trends == 1


def test_soc_tracker_coulomb_hold_during_brief_bms_dropout():
    tracker = BatterySocTracker()
    settings = {"bms": {"soc_mode": "rs485", "packs": [{"id": 1, "driver": "jk_ble"}]}}

    # Step 1: BMS online at 45.0% SOC on a 600Ah bank
    soc1, _ = tracker.update(
        settings=settings,
        battery_voltage=52.6,
        battery_amps=-20.0,
        inverter_soc=82.0,
        bms_bank={"connected_count": 6, "total_packs": 6, "weighted_soc": 45.0, "total_capacity_ah": 600.0},
    )
    assert soc1 == 45.0

    # Step 2: BMS drops offline briefly — must HOLD ~45% instead of jumping to inverter_soc 82%!
    soc2, _ = tracker.update(
        settings=settings,
        battery_voltage=52.5,
        battery_amps=-20.0,
        inverter_soc=82.0,
        bms_bank={"connected_count": 0, "total_packs": 6},
    )
    assert 44.0 <= soc2 <= 45.1


def test_import_original_icc_solar_db(tmp_path: Path):
    import sqlite3
    from openicm.importer import import_icm_database

    icc_db = tmp_path / "Solar.db"
    conn = sqlite3.connect(str(icc_db))
    conn.executescript(
        """
        CREATE TABLE DAILY_TOTALS (
            RECORD_DATE TEXT PRIMARY KEY,
            GRID_KWH_USED REAL, GRID_KWH REAL, KWH_CONSUMED REAL,
            SOLAR_KWH_USED REAL, SOLAR_KWH_PRODUCED REAL,
            MAX_PV_WATTS REAL, MAX_LOAD_WATTS REAL,
            BATTERY_USED REAL, BATTERY_CHARGE_KWH REAL
        );
        INSERT INTO DAILY_TOTALS VALUES ('2025-05-10', 4.5, 0.0, 18.2, 12.0, 21.5, 4200, 3100, 6.4, 7.1);
        CREATE TABLE HOURLY_TOTALS (
            ID INTEGER, RECORD_DATE TEXT,
            PV_PRODUCED_12 REAL, SOLAR_CONSUMED_12 REAL, GRID_CONSUMED_12 REAL
        );
        INSERT INTO HOURLY_TOTALS VALUES (1, '2025-05-10', 3.2, 1.5, 0.4);
        CREATE TABLE MINUTE_VALUES (
            ID INTEGER, RECORD_DATE TEXT, RECORD_TIME TEXT, WORK_MODE TEXT,
            TOTAL_ACTIVE_POWER REAL, TOTAL_PV_WATTS REAL,
            BATTERY_VOLTS REAL, BATTERY_AMPS REAL, BATTERY_WATTS REAL, BATTERY_SOC REAL
        );
        INSERT INTO MINUTE_VALUES VALUES (1, '2025-05-10', '12:00:00', 'Battery', 1500, 3200, 53.2, 32.0, 1700, 76.0);
        """
    )
    conn.commit()
    conn.close()

    target = Database(tmp_path / "openicm.db")
    stats = import_icm_database(icc_db, target, wipe_existing=True)
    assert stats["daily_rows"] == 1
    assert stats["hourly_rows"] == 1
    assert stats["trend_rows"] == 1

    hist = target.get_history(period="daily", days=3650, start_date="2025-05-01", end_date="2025-05-31")
    assert len(hist["items"]) == 1
    assert hist["items"][0]["grid_kwh"] == 4.5
    assert hist["items"][0]["pv_kwh"] == 21.5


def test_soc_tracker_waiting_for_bms():
    tracker = BatterySocTracker()
    settings = {"bms": {"soc_mode": "rs485", "packs": [{"id": 1, "driver": "jk_ble"}]}}
    # Before any live BMS packet arrives, waiting_for_bms should be True
    st0 = tracker.get_status(settings, {"connected_count": 0, "total_packs": 1})
    assert st0["waiting_for_bms"] is True

    # Once a live BMS packet arrives, waiting_for_bms becomes False
    st1 = tracker.get_status(settings, {"connected_count": 1, "total_packs": 1, "weighted_soc": 72.0})
    assert st1["waiting_for_bms"] is False


def test_v202_defaults_tariff_none_and_energy_unit_kwh():
    from openicm.config import DEFAULT_SETTINGS

    assert DEFAULT_SETTINGS["tariff"]["provider"] == "none"
    assert DEFAULT_SETTINGS["system"]["energy_unit"] == "kwh"
    assert DEFAULT_SETTINGS["bms"]["ble_adapter"] == ""


def test_v202_ble_5min_cooldown_and_countdown(monkeypatch):
    import time
    from openicm.bms.ble_bms import _SharedBleLoop

    loop = _SharedBleLoop()
    assert loop._reset_cooldown_sec == 300.0
    assert loop.get_next_reset_in_sec() is None

    # Simulate Linux with a recent reset 100s ago -> 2 offline rounds should set awaiting_reset (~200s remaining)
    monkeypatch.setattr("openicm.bms.ble_bms.sys.platform", "linux")
    loop._last_bt_reset_mono = time.monotonic() - 100.0
    assert loop.report_bank_round(6, 0) is False
    assert loop.report_bank_round(6, 0) is False
    rem = loop.get_next_reset_in_sec()
    assert rem is not None and 190 <= rem <= 205

    # Once any pack reconnects, countdown clears immediately
    assert loop.report_bank_round(6, 1) is False
    assert loop.get_next_reset_in_sec() is None


def test_v202_modbus_raw_read_commands():
    from openicm.drivers.deye_modbus import DeyeModbusDriver
    from openicm.drivers.growatt_modbus import GrowattModbusDriver

    class _FakeBus:
        def read_registers(self, addr, cnt, func_code=0x03, timeout=1.0):
            return [addr + i for i in range(cnt)]

    deye = DeyeModbusDriver({"inverters": [{"id": 1, "name": "Deye 1", "port": "/dev/ttyUSB0"}]})
    deye.units[0]["bus"] = _FakeBus()
    ok, resp = deye.send_raw_command("READ 182 3", inverter_id=1)
    assert ok is True
    assert resp == "Reg 182..184 (FC03): [182, 183, 184]"

    grow = GrowattModbusDriver({"inverters": [{"id": 1, "name": "Growatt 1", "port": "/dev/ttyUSB0"}]})
    grow.units[0]["bus"] = _FakeBus()
    ok2, resp2 = grow.send_raw_command("READ_IN 0 4", inverter_id=1)
    assert ok2 is True
    assert resp2 == "Reg 0..3 (FC04): [0, 1, 2, 3]"


def test_v202_pi30_parallel_bus_transport_skips_usb_open():
    from openicm.drivers.voltronic_pi30 import _PI30PortConnection

    conn = _PI30PortConnection({
        "id": 2,
        "name": "Inverter 2",
        "port": "parallel_bus",
        "transport": "parallel_bus",
        "serial_number": "92932201100002",
    })
    # Must open cleanly without touching serial/hidraw
    conn.open()
    assert conn._ser is None
    assert conn._hid_fd is None


def test_v203_manual_override_timezone_aware_no_500(tmp_path: Path):
    from openicm.automation import AutomationEngine

    db = Database(tmp_path / "ov_tz.db")
    db.update_settings({"system": {"timezone": "Europe/London"}})
    eng = AutomationEngine(db)
    ov = eng.set_override("GRID", "SOLAR_ONLY", duration_minutes=60, reason="Test TZ override")
    assert ov.expires_at.tzinfo is not None

    dec = eng.evaluate(None)
    assert dec.source == "override"
    assert dec.output_mode == "GRID"
    assert dec.charger_mode == "SOLAR_ONLY"


def test_v203_learned_capacity_does_not_runaway_on_partial_days():
    tracker = BatterySocTracker()
    settings = {
        "system": {"battery_nominal_v": 48},
        "bms": {"soc_mode": "coulomb", "coulomb_auto_hybrid": True, "coulomb_capacity_ah": 725.0},
    }
    t = 1000.0
    # Seed at full anchor first
    tracker.update(settings, 55.2, 1.0, 100.0, None, now_mono=t, back_to_battery_v=55.0, back_to_grid_v=48.0)
    # Simulate 5 partial days: discharge 250 Ah (never hits empty 48V), recharge 250 Ah to full 55.2V
    for _day in range(5):
        for _ in range(5):
            t += 180.0
            tracker.update(settings, 52.5, -100.0, 70.0, None, now_mono=t, back_to_battery_v=55.0, back_to_grid_v=48.0)
        for _ in range(5):
            t += 180.0
            tracker.update(settings, 53.5, 100.0, 95.0, None, now_mono=t, back_to_battery_v=55.0, back_to_grid_v=48.0)
        t += 60.0
        tracker.update(settings, 55.2, 1.0, 100.0, None, now_mono=t, back_to_battery_v=55.0, back_to_grid_v=48.0)
    # Must NOT have accumulated partial days into a runaway learned capacity!
    assert tracker._learned_capacity_ah == 0.0
    assert tracker._cycle_ah_charged == 0.0


def test_v203_pi30max_prefers_4digit_muchgc_and_parallel_raw_msg():
    from openicm.drivers.voltronic_pi30 import VoltronicPI30Driver

    drv = VoltronicPI30Driver({
        "driver": "voltronic_pi30max",
        "single_usb_parallel": False,
        "inverters": [
            {"id": 1, "name": "Inv 1", "port": "/dev/ttyUSB0", "transport": "serial"},
            {"id": 2, "name": "Inv 2", "port": "parallel_bus", "transport": "parallel_bus"},
        ],
    })
    sent = []
    drv._broadcast = lambda cmd, inv_id=None, role=None: (sent.append(cmd) or True, "ACK")
    ok, msg = drv.set_max_ac_charge_amps(80, inverter_id=1)
    assert ok is True
    assert sent[0] == "MUCHGC0080"

    ok_raw, msg_raw = drv.send_raw_command("QID", inverter_id=2)
    assert ok_raw is False
    assert "Parallel Bus" in msg_raw
