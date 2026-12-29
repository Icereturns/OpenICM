from __future__ import annotations

import struct

from openicm.bms.daly import (
    build_daly_request,
    parse_daly_90,
    parse_daly_93,
    parse_daly_95_frames,
    parse_daly_98_alarms,
    validate_daly_frame,
)
from openicm.bms.jk_bms import parse_jk_rs485_response
from openicm.bms.pylontech import parse_pylontech_pwr
from openicm.bms.seplos_pace import _seplos_chksum, build_seplos_telemetry_cmd, parse_seplos_telemetry
from openicm.bms.simulator import SimulatorBMSDriver
from openicm.bms.victron_vedirect import parse_vedirect_block


def test_daly_protocol_parsers():
    req = build_daly_request(0x90)
    assert len(req) == 13
    assert req[0] == 0xA5 and req[2] == 0x90
    assert validate_daly_frame(req) is not None

    # 53.2V, +15.0A (30000 + 150 = 30150), 82.5% SOC
    d90 = struct.pack(">HHHH", 532, 0, 30150, 825)
    p90 = parse_daly_90(d90)
    assert p90["pack_voltage"] == 53.2
    assert p90["pack_current"] == 15.0
    assert p90["soc"] == 82.5

    # Charge MOS ON, Discharge MOS ON, 240.5 Ah remaining
    d93 = bytes([1, 1, 1, 0]) + struct.pack(">I", 240500)
    p93 = parse_daly_93(d93)
    assert p93["charge_mos_on"] is True
    assert p93["discharge_mos_on"] is True
    assert p93["remaining_ah"] == 240.5

    # Cell voltage frame 1: 3.310V, 3.315V, 3.320V
    f1 = bytes([1]) + struct.pack(">HHH", 3310, 3315, 3320) + b"\x00"
    cells = parse_daly_95_frames([f1], cell_count=3)
    assert cells == [3.31, 3.315, 3.32]

    # Alarm byte 0 bit 0 = Cell OV L1, byte 6 bit 0 = Short Circuit
    d98 = bytes([0x01, 0, 0, 0, 0, 0, 0x01, 0])
    alarms = parse_daly_98_alarms(d98)
    codes = {a.code for a in alarms}
    assert codes == {"BMS_OV1", "BMS_SC"}


def test_jk_bms_rs485_parser():
    # Build valid JK RS485 Read-All response with 4 cells, temps, pack V/I/SOC, warning, MOS status
    tlv = bytearray()
    # 0x79: 4 cells (12 bytes)
    tlv.extend([0x79, 12])
    for idx, mv in enumerate([3310, 3318, 3315, 3322], start=1):
        tlv.append(idx)
        tlv.extend(struct.pack(">H", mv))
    tlv.extend(b"\x80" + struct.pack(">H", 31))  # MOS 31C
    tlv.extend(b"\x81" + struct.pack(">H", 24))  # T1 24C
    tlv.extend(b"\x82" + struct.pack(">H", 25))  # T2 25C
    tlv.extend(b"\x83" + struct.pack(">H", 5312))  # 53.12V
    tlv.extend(b"\x84" + struct.pack(">H", 0x8000 | 1250))  # +12.50A charging
    tlv.extend(bytes([0x85, 88]))  # 88% SOC
    tlv.extend(b"\x87" + struct.pack(">H", 45))  # 45 cycles
    tlv.extend(b"\x89" + struct.pack(">I", 280))  # 280 Ah
    tlv.extend(b"\x8B" + struct.pack(">H", 1 << 7))  # Cell diff warning
    tlv.extend(b"\x8C" + struct.pack(">H", 0x0007))  # Charge + Discharge + Balance ON

    header = bytearray(b"\x4E\x57\x00\x00\x00\x00\x00\x00\x06\x03\x00")
    body = header + tlv + b"\x68"
    # Length field excludes first 2 bytes (0x4E57) and includes 4-byte checksum
    frame_len = len(body) - 2 + 4
    body[2:4] = struct.pack(">H", frame_len)
    cs = sum(body) & 0xFFFFFFFF
    full = bytes(body) + struct.pack(">I", cs)

    tel = parse_jk_rs485_response(full)
    assert tel.connected is True
    assert len(tel.cell_voltages) == 4
    assert tel.cell_delta_mv == 12.0
    assert tel.pack_voltage == 53.12
    assert tel.pack_current == 12.5
    assert tel.soc == 88.0
    assert tel.balancing is True
    assert any(a.code == "JK_CELL_DIFF" for a in tel.alarms)


def test_pylontech_pwr_parser():
    sample = """
Power Volt   Curr   Tempr  Tlow   Thigh  Vlow   Vhigh  Base.St  Volt.St  Curr.St  Coulomb
1     52540  12300  25000  23000  24000  3498   3503   Charge   Normal   Normal   92%
2     52560  12100  25500  23100  24200  3499   3504   Charge   Normal   Normal   91%
"""
    tel = parse_pylontech_pwr(sample)
    assert tel.connected is True
    assert tel.pack_voltage == 52.55
    assert tel.pack_current == 24.4
    assert tel.soc == 91.5


def test_victron_vedirect_parser():
    block = "V\t52840\r\nI\t-18500\r\nSOC\t765\r\nT\t23\r\nAR\t4\r\n"
    tel = parse_vedirect_block(block)
    assert tel.connected is True
    assert tel.pack_voltage == 52.84
    assert tel.pack_current == -18.5
    assert tel.soc == 76.5
    assert any(a.code == "VIC_LSOC" for a in tel.alarms)


def test_seplos_pace_parser():
    cmd = build_seplos_telemetry_cmd(0)
    assert cmd.startswith(b"~20004642") and cmd.endswith(b"\r")

    # Build valid Seplos INFO payload: 2 cells (3310mV, 3320mV), 1 temp (25.0C -> 2981), +10.00A, 53.00V, 200.00Ah rem, 280.00Ah cap, 71.4% SOC, 12 cycles
    info = "0000" + "02" + f"{3310:04X}{3320:04X}" + "01" + f"{2981:04X}" + f"{1000:04X}{5300:04X}{20000:04X}" + "0A" + f"{28000:04X}{714:04X}{12:04X}"
    body = "200046000000" + info
    frame = f"~{body}{_seplos_chksum(body)}\r".encode("ascii")
    tel = parse_seplos_telemetry(frame)
    assert tel.connected is True
    assert tel.cell_voltages == [3.31, 3.32]
    assert tel.temperatures_c == [25.0]
    assert tel.pack_current == 10.0
    assert tel.pack_voltage == 53.0
    assert tel.soc == 71.4
    assert tel.cycles == 12


def test_bms_simulator():
    sim = SimulatorBMSDriver({"id": 1, "name": "Battery 1", "cell_count": 16, "capacity_ah": 725})
    tel = sim.poll(fallback_voltage=53.12, fallback_amps=25.0, fallback_soc=80.0)
    assert tel.connected is True
    assert len(tel.cell_voltages) == 16
    assert abs(tel.soc - 80.0) <= 1.5
