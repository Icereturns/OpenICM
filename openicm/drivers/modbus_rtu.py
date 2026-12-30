from __future__ import annotations

import struct
import threading
import time
from typing import Any, List, Optional, Tuple

try:
    import serial
except ImportError:
    serial = None  # type: ignore


def modbus_crc16(data: bytes) -> int:
    """Compute standard Modbus RTU CRC-16 (polynomial 0xA001, init 0xFFFF)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def build_read_registers_frame(slave_id: int, func_code: int, start_addr: int, count: int) -> bytes:
    """Build a Modbus RTU Read Holding (0x03) or Read Input (0x04) Registers request."""
    body = struct.pack(">BBHH", slave_id & 0xFF, func_code & 0xFF, start_addr & 0xFFFF, count & 0xFFFF)
    crc = modbus_crc16(body)
    return body + struct.pack("<H", crc)


def build_write_single_register_frame(slave_id: int, addr: int, value: int) -> bytes:
    """Build a Modbus RTU Write Single Register (0x06) request."""
    body = struct.pack(">BBHH", slave_id & 0xFF, 0x06, addr & 0xFFFF, value & 0xFFFF)
    crc = modbus_crc16(body)
    return body + struct.pack("<H", crc)


def parse_read_registers_response(raw: bytes, expected_slave: int, expected_func: int, expected_count: int) -> Optional[List[int]]:
    """Validate CRC and extract uint16 register values from a Modbus RTU 0x03/0x04 response."""
    expected_bytes = 5 + expected_count * 2
    if len(raw) < expected_bytes:
        return None
    # Locate matching slave + function header in case of leading line noise
    for offset in range(0, len(raw) - expected_bytes + 1):
        if raw[offset] == (expected_slave & 0xFF) and raw[offset + 1] == (expected_func & 0xFF):
            byte_len = raw[offset + 2]
            if byte_len != expected_count * 2:
                continue
            frame = raw[offset : offset + 3 + byte_len + 2]
            if len(frame) < 3 + byte_len + 2:
                continue
            calc_crc = modbus_crc16(frame[:-2])
            recv_crc = struct.unpack("<H", frame[-2:])[0]
            if calc_crc == recv_crc:
                return list(struct.unpack(f">{expected_count}H", frame[3 : 3 + byte_len]))
    return None


def to_s16(val: int) -> int:
    """Convert unsigned 16-bit register to signed 16-bit integer."""
    return val - 65536 if val >= 32768 else val


class ModbusRTUPort:
    """Thread-safe serial Modbus RTU transport (zero extra dependencies beyond pyserial)."""

    def __init__(self, port: str, baudrate: int = 9600, slave_id: int = 1):
        self.port = port
        self.baudrate = baudrate
        self.slave_id = slave_id
        self._lock = threading.Lock()
        self._ser: Any = None

    def open(self) -> None:
        with self._lock:
            if self._ser is not None and getattr(self._ser, "is_open", False):
                return
            if serial is None:
                raise RuntimeError("pyserial is not installed")
            self._ser = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                bytesize=8,
                parity="N",
                stopbits=1,
                timeout=1.2,
                write_timeout=1.2,
            )

    def close(self) -> None:
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None

    def read_registers(self, start_addr: int, count: int, func_code: int = 0x03, timeout: float = 1.5) -> Optional[List[int]]:
        frame = build_read_registers_frame(self.slave_id, func_code, start_addr, count)
        expected_len = 5 + count * 2
        with self._lock:
            if self._ser is None or not getattr(self._ser, "is_open", False):
                self.open()
            try:
                self._ser.reset_input_buffer()
            except Exception:
                pass
            self._ser.write(frame)
            self._ser.flush()
            deadline = time.monotonic() + timeout
            buf = bytearray()
            while time.monotonic() < deadline and len(buf) < expected_len + 8:
                chunk = self._ser.read(max(1, expected_len - len(buf)))
                if chunk:
                    buf.extend(chunk)
                    parsed = parse_read_registers_response(bytes(buf), self.slave_id, func_code, count)
                    if parsed is not None:
                        return parsed
                else:
                    time.sleep(0.03)
            return parse_read_registers_response(bytes(buf), self.slave_id, func_code, count)

    def write_register(self, addr: int, value: int, timeout: float = 1.5) -> bool:
        frame = build_write_single_register_frame(self.slave_id, addr, value)
        with self._lock:
            if self._ser is None or not getattr(self._ser, "is_open", False):
                self.open()
            try:
                self._ser.reset_input_buffer()
            except Exception:
                pass
            self._ser.write(frame)
            self._ser.flush()
            time.sleep(0.15)
            resp = self._ser.read(8)
            return len(resp) >= 8 and resp[:6] == frame[:6]
