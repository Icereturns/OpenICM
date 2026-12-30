from openicm.drivers.voltronic_pi18 import (
    build_pi18_command,
    parse_pi18_fws,
    parse_pi18_gs,
    parse_pi18_response,
)
from openicm.drivers.voltronic_pi16_pi17 import (
    build_pi16_17_command,
    parse_pi16_17_gs,
    parse_pi16_17_ps,
    parse_pi16_17_response,
)
from openicm.drivers.voltronic_pi30 import crc16_xmodem


def test_pi18_framing_and_gs_parser():
    frame = build_pi18_command("GS", is_set=False)
    assert frame.startswith(b"^P005GS")
    assert frame.endswith(b"\r")

    body = b"^D1062300,500,2302,500,01200,01150,023,524,524,022,000,082,038,034,033,01500,00800,3200,3100"
    raw = body + crc16_xmodem(body) + b"\r"
    ok, payload = parse_pi18_response(raw)
    assert ok is True
    gs = parse_pi18_gs(payload)
    assert gs["grid_voltage"] == 230.0
    assert gs["ac_output_active_w"] == 1150.0
    assert gs["battery_voltage"] == 52.4
    assert gs["battery_soc"] == 82.0
    assert gs["pv1_watts"] == 1500.0
    assert gs["pv2_watts"] == 800.0

    fc, alarms = parse_pi18_fws("00,0,1,0,0,0,0,0,0")
    assert fc == "00"
    assert len(alarms) == 1
    assert alarms[0].description == "Over Temperature"


def test_pi16_and_pi17_framing_and_parsers():
    f16 = build_pi16_17_command("GS", use_crc=False)
    assert f16 == b"^P003GS\r"
    f17 = build_pi16_17_command("GS", use_crc=True)
    assert f17.startswith(b"^P005GS")
    assert f17.endswith(b"\r")

    ok, payload = parse_pi16_17_response(b"^D0783500,3400,0500,0400,528,085,+150,2310,0000,0000,5000,050,000,000,2305,0000,0000,5000,0,0,0,32,38\r")
    assert ok is True
    gs = parse_pi16_17_gs(payload)
    assert gs["pv1_voltage"] == 350.0
    assert gs["pv1_current"] == 5.0
    assert gs["battery_voltage"] == 52.8
    assert gs["battery_soc"] == 85.0
    assert gs["battery_charge_amps"] == 15.0
    assert gs["heatsink_temp_c"] == 38.0

    ps = parse_pi16_17_ps("1750,1360,500,0,0,500,1200,0,0,1200,1280,24")
    assert ps["grid_watts"] == 500.0
    assert ps["ac_output_active_w"] == 1200.0
    assert ps["load_percent"] == 24.0


def test_hardware_catalog_families_and_capabilities():
    from openicm.drivers.models import get_catalog_payload, get_model_spec

    cat = get_catalog_payload()
    fam_ids = [f["id"] for f in cat["families"]]
    assert fam_ids == [
        "voltronic_pi30max", "voltronic_pi30", "voltronic_pi18", "voltronic_pi17", "voltronic_pi16",
        "deye_modbus", "growatt_modbus",
    ]

    # MKS2-11000 Twin supports Dual MPPT, Dual AC Output, RGB LED — NOT grid feed-in
    mks2 = get_model_spec("mks2_11000")
    assert mks2["features"]["dual_mppt"] is True
    assert mks2["features"]["dual_ac_output"] is True
    assert mks2["features"]["rgb_led_ring"] is True
    assert mks2["features"]["grid_feed_in"] is False

    # Classic Axpert King 5kW: single MPPT, no Dual AC Output, no RGB LED, no Grid Feed-In
    king = get_model_spec("king_5k")
    assert king["features"]["dual_mppt"] is False
    assert king["features"]["dual_ac_output"] is False
    assert king["features"]["rgb_led_ring"] is False
    assert king["features"]["grid_feed_in"] is False

    # InfiniSolar PI18 Hybrid: Grid Feed-In enabled, no off-grid QFLAG/equalization
    infini = get_model_spec("infini_v_5k")
    assert infini["features"]["grid_feed_in"] is True
    assert infini["features"]["dual_ac_output"] is False


def test_guess_model_from_probe():
    from openicm.drivers.models import guess_model_from_probe

    assert guess_model_from_probe(qpi="PI30", qmn="MKS2-11000", rated_ac_w=11000, has_pv2=True) == "mks2_11000"
    assert guess_model_from_probe(qpi="PI30MAX", qmn="Axpert Ultra 11K", rated_ac_w=11000, has_pv2=True) == "axpert_ultra_11k"
    assert guess_model_from_probe(qpi="PI30", qmn="KING-5000", rated_ac_w=5000, has_pv2=False) == "king_5k"
    assert guess_model_from_probe(qpi="PI30", qmn="", rated_ac_w=3000, battery_nominal_v=24.0) == "mks_3k_24v"
    assert guess_model_from_probe(qpi="PI18", qmn="", rated_ac_w=5600) == "infini_v_5k"
    assert guess_model_from_probe(qpi="PI17", qmn="", rated_ac_w=10000) == "mpi_hybrid_10k"
