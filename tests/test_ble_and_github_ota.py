import struct
from unittest.mock import MagicMock, patch

from openicm.bms.ble_bms import (
    BluetoothBMSDriver,
    guess_ble_driver_from_name,
    parse_jbd_basic_info,
    parse_jbd_cells,
    parse_jk_ble_cell_info,
)
from openicm.updater import check_github_release, parse_semver


def test_guess_ble_driver_from_name():
    assert guess_ble_driver_from_name("JK-B2A24S20P") == "jk_ble"
    assert guess_ble_driver_from_name("DL-40123456") == "daly_ble"
    assert guess_ble_driver_from_name("DalyBMS-16S") == "daly_ble"
    assert guess_ble_driver_from_name("xiaoxiang-bms") == "jbd_ble"
    assert guess_ble_driver_from_name("OverkillSolar") == "jbd_ble"
    assert guess_ble_driver_from_name("LiTime-48V100Ah") == "jbd_ble"
    assert guess_ble_driver_from_name("", "40:16:AA:BB:CC:DD") == "daly_ble"
    assert guess_ble_driver_from_name("UnknownDevice") == "jk_ble"


def test_parse_jk_ble_cell_info():
    buf = bytearray(210)
    buf[0:5] = b"\x55\xaa\xeb\x90\x02"
    # 4 cells: 3.310V, 3.315V, 3.320V, 3.325V
    for i, mv in enumerate([3310, 3315, 3320, 3325]):
        struct.pack_into("<H", buf, 6 + i * 2, mv)
    struct.pack_into("<h", buf, 144, 315)      # MOS temp 31.5 C
    struct.pack_into("<I", buf, 150, 53120)    # Pack V 53.12 V
    struct.pack_into("<i", buf, 158, -18500)   # Pack I -18.5 A
    struct.pack_into("<h", buf, 162, 245)      # T1 24.5 C
    struct.pack_into("<h", buf, 164, 250)      # T2 25.0 C
    struct.pack_into("<h", buf, 170, 120)      # Balance current 0.12 A
    buf[173] = 84                              # SOC 84%
    struct.pack_into("<I", buf, 174, 235200)   # Remaining 235.2 Ah
    struct.pack_into("<I", buf, 178, 280000)   # Nominal 280.0 Ah
    struct.pack_into("<I", buf, 182, 42)       # 42 cycles
    buf[198] = 1                               # Charge MOS ON
    buf[199] = 1                               # Discharge MOS ON

    parsed = parse_jk_ble_cell_info(bytes(buf))
    assert parsed["cell_voltages"] == [3.31, 3.315, 3.32, 3.325]
    assert parsed["pack_voltage"] == 53.12
    assert parsed["pack_current"] == -18.5
    assert parsed["soc"] == 84.0
    assert parsed["remaining_ah"] == 235.2
    assert parsed["capacity_ah"] == 280.0
    assert parsed["cycles"] == 42
    assert parsed["mos_temp_c"] == 31.5
    assert parsed["temperatures_c"] == [24.5, 25.0]
    assert parsed["charge_mos_on"] is True
    assert parsed["discharge_mos_on"] is True
    assert parsed["balancing"] is True


def test_parse_jbd_basic_info_and_cells():
    # Build 0x03 Basic Info payload (27 bytes: 23 fixed + 2 NTCs)
    payload = bytearray(27)
    struct.pack_into(">H", payload, 0, 5280)   # 52.80 V
    struct.pack_into(">h", payload, 2, 1250)   # +12.50 A
    struct.pack_into(">H", payload, 4, 21000)  # 210.0 Ah
    struct.pack_into(">H", payload, 6, 28000)  # 280.0 Ah
    struct.pack_into(">H", payload, 8, 17)     # 17 cycles
    struct.pack_into(">H", payload, 12, 0x0001)  # Balancing active
    struct.pack_into(">H", payload, 16, 0x0001)  # Bit 0: Cell Over-Voltage
    payload[19] = 75                           # SOC 75%
    payload[20] = 0x03                         # Charge + Discharge MOS ON
    payload[21] = 4                            # 4 cells
    payload[22] = 2                            # 2 NTC sensors
    struct.pack_into(">H", payload, 23, 2981)  # 25.0 C
    struct.pack_into(">H", payload, 25, 2991)  # 26.0 C
    frame = b"\xdd\x03\x00" + bytes([len(payload)]) + bytes(payload) + b"\x00\x00\x77"

    info = parse_jbd_basic_info(frame)
    assert info["pack_voltage"] == 52.8
    assert info["pack_current"] == 12.5
    assert info["remaining_ah"] == 210.0
    assert info["capacity_ah"] == 280.0
    assert info["soc"] == 75.0
    assert info["cycles"] == 17
    assert info["charge_mos_on"] is True
    assert info["discharge_mos_on"] is True
    assert info["balancing"] is True
    assert info["temperatures_c"] == [25.0, 26.0]
    assert len(info["alarms"]) == 1 and info["alarms"][0].code == "JBD_COV"

    # Build 0x04 Cell Voltages frame (4 cells)
    cell_payload = struct.pack(">HHHH", 3301, 3305, 3310, 3308)
    cell_frame = b"\xdd\x04\x00" + bytes([len(cell_payload)]) + cell_payload + b"\x00\x00\x77"
    assert parse_jbd_cells(cell_frame) == [3.301, 3.305, 3.31, 3.308]


def test_bluetooth_bms_pause_resume():
    drv = BluetoothBMSDriver({"port": "AA:BB:CC:DD:EE:FF", "name": "Test BLE"}, protocol="jk_ble")
    assert drv.is_paused() is False
    drv.pause(300)
    assert drv.is_paused() is True
    assert drv.pause_remaining_seconds() > 290
    drv.resume()
    assert drv.is_paused() is False
    assert drv.pause_remaining_seconds() == 0


def test_parse_semver():
    assert parse_semver("v1.6.0") > parse_semver("v1.5.2")
    assert parse_semver("1.6.0") == parse_semver("v1.6.0")
    assert parse_semver("v2.0.0") > parse_semver("v1.9.9")
    assert parse_semver("v1.5.2") < parse_semver("1.10.0")


def test_check_github_release_mocked():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "tag_name": "v1.6.0",
        "name": "OpenICM v1.6.0",
        "published_at": "2026-12-28T12:00:00Z",
        "body": "Bluetooth BLE BMS + GitHub OTA Updates",
        "html_url": "https://github.com/Icereturns/OpenICM/releases/tag/v1.6.0",
        "assets": [
            {
                "name": "OpenICM-v1.6.0-Pi-Desktop.img.xz",
                "browser_download_url": "https://example.com/pi.img.xz",
            },
            {
                "name": "OpenICM-v1.6.0-Release.zip",
                "browser_download_url": "https://example.com/OpenICM-v1.6.0-Release.zip",
            },
        ],
    }
    mock_client = MagicMock()
    mock_client.__enter__.return_value.get.return_value = mock_resp

    with patch("httpx.Client", return_value=mock_client):
        res_newer = check_github_release("Icereturns/OpenICM", "1.5.2")
        assert res_newer["ok"] is True
        assert res_newer["update_available"] is True
        assert res_newer["latest_version"] == "1.6.0"
        assert res_newer["asset_name"] == "OpenICM-v1.6.0-Release.zip"

        res_same = check_github_release("Icereturns/OpenICM", "1.6.0")
        assert res_same["ok"] is True
        assert res_same["update_available"] is False
