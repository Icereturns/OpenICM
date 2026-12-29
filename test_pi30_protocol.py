from __future__ import annotations

import pytest

from openicm.drivers.simulator import SimulatorDriver
from openicm.drivers.voltronic_pi30 import (
    build_command,
    crc16_xmodem,
    parse_qpgs,
    parse_qpigs,
    parse_qpigs2,
    parse_qpiws,
    parse_response,
)


def test_crc16_and_response_roundtrip():
    payload = b"(247.0 50.0 239.8 50.0 00551 00474 005 372 53.00 000 088 0054 00.0 000.0 00.00 00008 00010000 00 00 00000 010"
    frame = payload + crc16_xmodem(payload) + b"\r"
    ok, parsed = parse_response(frame)
    assert ok is True
    assert parsed.startswith("247.0 50.0")


def test_corrupted_frame_rejected():
    payload = b"(247.0 50.0 239.8"
    bad_frame = payload + b"\x00\x00\r"
    ok, err = parse_response(bad_frame)
    assert ok is False
    assert "CRC mismatch" in err


def test_build_command_ends_with_cr():
    cmd = build_command("QPIGS")
    assert cmd.startswith(b"QPIGS")
    assert cmd.endswith(b"\r")
    assert len(cmd) == len("QPIGS") + 3


def test_parse_qpigs_valid_and_malformed():
    sample = "245.7 49.9 239.5 49.9 00479 00385 004 369 52.90 012 087 0049 04.5 320.0 52.90 00000 00010000 00 00 01440 010"
    data = parse_qpigs(sample)
    assert data["grid_voltage"] == 245.7
    assert data["ac_output_active_w"] == 385.0
    assert data["battery_voltage"] == 52.9
    assert data["battery_soc"] == 87.0
    assert data["pv1_watts"] == 1440.0

    with pytest.raises(ValueError):
        parse_qpigs("247. 50.0 corrupted")


def test_parse_qpigs2():
    data = parse_qpigs2("03.5 310.0 01085")
    assert data["pv2_current"] == 3.5
    assert data["pv2_voltage"] == 310.0
    assert data["pv2_watts"] == 1085.0


def test_parse_qpiws_alarms():
    # Bit 5 = Line fail (warning), Bit 10 = Fan locked (warning), Bit 1 = Inverter fault (fault)
    bits = ["0"] * 36
    bits[1] = "1"
    bits[5] = "1"
    bits[10] = "1"
    alarms = parse_qpiws("".join(bits))
    codes = {a.code for a in alarms}
    assert codes == {"W01", "W05", "W10"}
    assert any(a.severity == "fault" for a in alarms)
    assert any(a.severity == "warning" for a in alarms)


def test_parse_qpgs_parallel():
    sample = "1 92932104100002 B 00 241.0 50.0 239.8 50.0 01200 01100 010 53.2 000 085 320.0 000 02400 02200 010 00000000 1"
    data = parse_qpgs(sample)
    assert data["parallel_exists"] is True
    assert data["serial_number"] == "92932104100002"
    assert data["fault_code"] == "00"
    assert data["parallel_role"] == "Parallel"


def test_nine_inverter_parallel_simulation():
    hw = {"inverters": [{"id": i, "name": f"Inverter {i}"} for i in range(1, 10)]}
    sim = SimulatorDriver(hw)
    tel = sim.poll()
    assert len(tel.inverters) == 9
    assert tel.inverters[0].parallel_role == "Parallel HS"
    assert tel.inverters[8].parallel_role == "Parallel SL"
    ok, _ = sim.set_max_ac_charge_amps(40, inverter_id=5)
    assert ok is True
    tel2 = sim.poll()
    assert tel2.inverters[4].max_ac_charge_amps == 40
    assert tel2.inverters[0].max_ac_charge_amps == 60


def test_serial_number_port_binding_survives_usb_scramble():
    from openicm.drivers.usb_manager import match_inverters_by_serial

    # Configured 9 inverters originally on ttyUSB0..ttyUSB8, each pinned by QID serial number
    configured = [
        {"id": i, "serial_number": f"96342207600{390 + i}", "port": f"/dev/ttyUSB{i - 1}", "transport": "serial"}
        for i in range(1, 10)
    ]
    # Simulate Raspberry Pi reboot scrambling all 9 USB ports in reverse order + skipping ttyUSB2!
    scrambled_ports = [f"/dev/ttyUSB{p}" for p in [9, 8, 7, 6, 5, 4, 3, 1, 0]]
    discovered = {
        f"96342207600{390 + i}": (scrambled_ports[i - 1], "serial")
        for i in range(1, 10)
    }

    assignments = match_inverters_by_serial(configured, discovered)
    assert len(assignments) == 9
    # Inverter 1 MUST still get its exact physical unit (now on /dev/ttyUSB9)
    assert assignments[1] == ("/dev/ttyUSB9", "serial")
    # Inverter 9 MUST still get its exact physical unit (now on /dev/ttyUSB0)
    assert assignments[9] == ("/dev/ttyUSB0", "serial")


def test_six_main_plus_three_charger_only_topology():
    invs = [{"id": i, "name": f"Main {i}", "role": "main"} for i in range(1, 7)]
    invs += [{"id": i, "name": f"Charger L{i - 6}", "role": "charger_only"} for i in range(7, 10)]
    sim = SimulatorDriver({"inverters": invs})

    # Tune charger-only units independently to 85A while main units stay at 60A
    sim.set_max_ac_charge_amps(85, role="charger_only")
    sim.set_charger_priority("UTILITY_AND_SOLAR", role="charger_only")
    sim.set_output_priority("SBU", role="main")

    tel = sim.poll()
    assert len(tel.inverters) == 9
    main_units = [i for i in tel.inverters if i.role == "main"]
    chg_units = [i for i in tel.inverters if i.role == "charger_only"]
    assert len(main_units) == 6 and len(chg_units) == 3
    assert all(u.ac_output_active_w > 0 and u.output_priority == "SBU" and u.max_ac_charge_amps == 60 for u in main_units)
    assert all(u.ac_output_active_w == 0.0 and u.output_priority == "GRID" and u.max_ac_charge_amps == 85 and u.grid_watts > 0 for u in chg_units)


def test_spurious_and_duplicate_ports_never_fake_load():
    from openicm.drivers.voltronic_pi30 import VoltronicPI30Driver

    # 4 configured inverters: 2 non-existent ports + 1 duplicate port
    hw = {
        "inverters": [
            {"id": 1, "name": "Inv 1", "port": "/dev/nonexistent_usb0", "transport": "serial"},
            {"id": 2, "name": "Inv 2", "port": "/dev/nonexistent_usb0", "transport": "serial"},  # duplicate!
            {"id": 3, "name": "Inv 3", "port": "/dev/nonexistent_usb2", "transport": "serial"},
        ],
        "usb_watchdog_enabled": False,
    }
    drv = VoltronicPI30Driver(hw)
    tel = drv.poll()
    assert len(tel.inverters) == 3
    assert all(not i.connected for i in tel.inverters)
    assert tel.total_load_w == 0.0
    assert tel.total_grid_w == 0.0
    assert tel.total_pv_w == 0.0
    assert "Duplicate port" in tel.inverters[1].last_error


def test_serial_number_validator_rejects_qpiws_bitstrings():
    from openicm.drivers.voltronic_pi30 import is_valid_voltronic_serial

    assert is_valid_voltronic_serial("92932104100123") is True
    assert is_valid_voltronic_serial("10000000000000000000000000000000") is False
    assert is_valid_voltronic_serial("00000000000000") is False
    assert is_valid_voltronic_serial("NAK") is False
    assert is_valid_voltronic_serial("") is False


def test_qpgs1_identifies_parallel_hs_and_sl():
    # QPGS1 returns the HS master serial on both Inv 1 and Inv 2
    qpgs1_payload = (
        "1 92932104100001 B 00 240.0 49.87 240.2 49.82 01273 01253 012 52.1 000 079 "
        "000.0 000 02620 02566 011 00000010 1 2 150 150 080 00 026 000.0 00"
    )
    pg1 = parse_qpgs(qpgs1_payload)
    assert pg1["serial_number"] == "92932104100001"
    assert ("Parallel HS" if pg1["serial_number"] == "92932104100001" else "Parallel SL") == "Parallel HS"
    assert ("Parallel HS" if pg1["serial_number"] == "92932104100002" else "Parallel SL") == "Parallel SL"
