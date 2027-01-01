from __future__ import annotations

import asyncio
import glob
import logging
import os
import re
import struct
import subprocess
import sys
import threading
import time
from typing import Any, Coroutine, Dict, List, Optional, Tuple, TypeVar

_T = TypeVar("_T")


def detect_bluez_version() -> Optional[Tuple[int, int]]:
    """Return installed Linux BlueZ (major, minor) version tuple, or None if unavailable."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        res = subprocess.run(
            ["bluetoothd", "--version"],
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        m = re.search(r"(\d+)\.(\d+)", (res.stdout or "") + " " + (res.stderr or ""))
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return None


def list_bluetooth_adapters() -> List[Dict[str, Any]]:
    """
    Enumerate Linux Bluetooth HCI adapters (/sys/class/bluetooth/hci*) and classify
    each as Built-in (UART/SDIO) vs USB Dongle so users can switch adapters in the UI.
    """
    if not sys.platform.startswith("linux"):
        return []
    adapters: List[Dict[str, Any]] = []
    paths = sorted(glob.glob("/sys/class/bluetooth/hci*"))
    for p in paths:
        hci = os.path.basename(p)
        if not re.match(r"^hci\d+$", hci):
            continue
        real_dev = ""
        try:
            real_dev = os.path.realpath(os.path.join(p, "device"))
        except Exception:
            pass
        is_usb = "/usb" in real_dev.lower()
        kind = "usb" if is_usb else "builtin"
        addr = ""
        try:
            with open(os.path.join(p, "address"), "r", encoding="utf-8") as fh:
                addr = fh.read().strip().upper()
        except Exception:
            pass
        tag = "USB Dongle" if is_usb else "Built-in"
        label = f"{hci} ({tag})" + (f" · {addr}" if addr else "")
        adapters.append({"id": hci, "label": label, "type": kind, "address": addr})
    return adapters


class _SharedBleLoop:
    """
    Single persistent asyncio event loop & serialization lock for all BLE BMS polls.
    Enforces a short cooldown between BLE connections to avoid BlueZ InProgress
    contention across multi-pack banks, and triggers a best-effort BlueZ reset if
    the adapter becomes wedged.
    """

    def __init__(self) -> None:
        self._init_lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ble_lock: Optional[asyncio.Lock] = None
        self._next_allowed_mono: float = 0.0
        self._in_progress_streak: int = 0
        self._last_bt_reset_mono: float = 0.0
        self._resets_today: int = 0
        self._resets_date: str = ""
        self._all_offline_rounds: int = 0
        self._awaiting_reset: bool = False
        self._reset_cooldown_sec: float = 300.0

    def get_resets_today(self) -> int:
        from datetime import date
        today = date.today().isoformat()
        if self._resets_date != today:
            self._resets_date = today
            self._resets_today = 0
        return self._resets_today

    def get_next_reset_in_sec(self) -> Optional[int]:
        """Return seconds remaining until the next automatic BlueZ reset, or None if not awaiting reset."""
        if not self._awaiting_reset:
            return None
        if self._last_bt_reset_mono <= 0.0:
            return 1
        rem = self._reset_cooldown_sec - (time.monotonic() - self._last_bt_reset_mono)
        return max(1, int(round(rem)))

    def _increment_resets_today(self) -> None:
        from datetime import date
        today = date.today().isoformat()
        if self._resets_date != today:
            self._resets_date = today
            self._resets_today = 0
        self._resets_today += 1

    def report_bank_round(self, total_ble: int, connected_ble: int) -> bool:
        """
        Called after each BMS poll round. If ALL configured BLE packs are offline
        for 2 consecutive full rounds (e.g. BlueZ Busy 0x0a), trigger automatic
        bluetooth.service restart (with a 5-minute cooldown) and expose countdown.
        """
        if total_ble <= 0 or connected_ble > 0:
            self._all_offline_rounds = 0
            self._awaiting_reset = False
            return False
        self._all_offline_rounds += 1
        if self._all_offline_rounds >= 2:
            if self._maybe_recover_bluez(min_cooldown_sec=self._reset_cooldown_sec, reason="all BLE BMS packs offline"):
                self._all_offline_rounds = 0
                self._awaiting_reset = False
                return True
            if sys.platform.startswith("linux"):
                self._awaiting_reset = True
        return False

    def _ensure_started(self) -> asyncio.AbstractEventLoop:
        with self._init_lock:
            if self._loop is None or self._loop.is_closed():
                loop = asyncio.new_event_loop()
                ready = threading.Event()

                def _run() -> None:
                    asyncio.set_event_loop(loop)
                    self._ble_lock = asyncio.Lock()
                    ready.set()
                    loop.run_forever()

                t = threading.Thread(target=_run, name="openicm-ble-loop", daemon=True)
                t.start()
                ready.wait(timeout=5.0)
                self._loop = loop
                self._thread = t
            return self._loop

    def _maybe_recover_bluez(self, min_cooldown_sec: float = 300.0, reason: str = "BlueZ InProgress/Timeout") -> bool:
        if not sys.platform.startswith("linux"):
            return False
        now = time.monotonic()
        if self._last_bt_reset_mono > 0.0 and (now - self._last_bt_reset_mono) < min_cooldown_sec:
            return False
        self._last_bt_reset_mono = now
        self._in_progress_streak = 0
        self._increment_resets_today()
        logger.warning(
            "BLE recovery triggered (%s) — restarting bluetooth service (resets today: %d)",
            reason,
            self._resets_today,
        )
        try:
            subprocess.run(
                [
                    "bash",
                    "-c",
                    "sudo -n systemctl restart bluetooth 2>/dev/null || sudo -n hciconfig hci0 reset 2>/dev/null || true",
                ],
                timeout=12.0,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._next_allowed_mono = time.monotonic() + 4.0
            return True
        except Exception:
            return False

    def run(self, coro: Coroutine[Any, Any, _T], timeout: float = 20.0) -> _T:
        loop = self._ensure_started()
        inner_timeout = max(3.0, timeout - 2.0)

        async def _serialized() -> _T:
            assert self._ble_lock is not None
            async with self._ble_lock:
                wait_s = self._next_allowed_mono - time.monotonic()
                if wait_s > 0:
                    await asyncio.sleep(min(wait_s, 5.0))
                try:
                    res = await asyncio.wait_for(coro, timeout=inner_timeout)
                    self._in_progress_streak = 0
                    self._next_allowed_mono = time.monotonic() + 2.5
                    return res
                except Exception as exc:
                    msg = str(exc)
                    if isinstance(exc, asyncio.TimeoutError) or "InProgress" in msg or "Timeout" in type(exc).__name__:
                        self._in_progress_streak += 1
                        self._next_allowed_mono = time.monotonic() + 3.5
                    else:
                        self._next_allowed_mono = time.monotonic() + 2.5
                    raise

        fut = asyncio.run_coroutine_threadsafe(_serialized(), loop)
        try:
            return fut.result(timeout=timeout)
        except Exception as exc:
            fut.cancel()
            msg = str(exc)
            if isinstance(exc, TimeoutError) or "InProgress" in msg:
                self._in_progress_streak += 1
                self._next_allowed_mono = time.monotonic() + 3.0
            if self._in_progress_streak >= 6:
                self._maybe_recover_bluez()
            raise


_SHARED_BLE = _SharedBleLoop()

from openicm.bms.base import BMSDriver, BMSTelemetry
from openicm.drivers.base import AlarmItem
from openicm.bms.daly import (
    build_daly_request,
    parse_daly_90,
    parse_daly_93,
    parse_daly_95_frames,
    parse_daly_98_alarms,
    validate_daly_frame,
)

logger = logging.getLogger("openicm.bms.ble")

try:
    from bleak import BleakClient, BleakScanner
    BLEAK_AVAILABLE = True
except ImportError:
    BleakClient = None  # type: ignore
    BleakScanner = None  # type: ignore
    BLEAK_AVAILABLE = False


# Known BLE GATT Service & Characteristic UUIDs for popular solar BMS modules
JK_SERVICE_UUID = "0000ffe0-0000-1000-8000-00805f9b34fb"
JK_CHAR_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"

DALY_SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
DALY_NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
DALY_WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

JBD_SERVICE_UUID = "0000ff00-0000-1000-8000-00805f9b34fb"
JBD_NOTIFY_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
JBD_WRITE_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"

# JK BLE request frames: Device Info wake-up (0x97) & Cell Info (0x96)
JK_BLE_REQ_DEVICE_INFO = bytes([
    0xAA, 0x55, 0x90, 0xEB, 0x97, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x11,
])
JK_BLE_REQ_CELL_INFO = bytes([
    0xAA, 0x55, 0x90, 0xEB, 0x96, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x10,
])


def guess_ble_driver_from_name(name: str, address: str = "") -> str:
    """Guess the most likely OpenICM BLE BMS driver from a Bluetooth device name or MAC prefix."""
    n = (name or "").strip().upper()
    a = (address or "").strip().upper()
    if n.startswith("JK-") or n.startswith("JK_") or "JIKONG" in n:
        return "jk_ble"
    if n.startswith("DL-") or "DALY" in n or a.startswith("40:16:") or a.startswith("40:17:"):
        return "daly_ble"
    if any(k in n for k in ("XIAOXIANG", "JBD", "OVERKILL", "LLT", "SP16S", "SP20S")):
        return "jbd_ble"
    if any(k in n for k in ("LITIME", "REDODO", "POWERQUEEN", "SOK", "ANT-BMS", "SEPLOS")):
        return "jbd_ble"
    return "jk_ble"


def parse_jk_ble_cell_info(frame: bytes) -> Dict[str, Any]:
    """
    Parse a 300-byte JK BMS BLE Cell Info frame (header 55 AA EB 90 02 ...).
    Extracts up to 24 cell voltages (mV -> V), pack voltage, current, SOC,
    remaining/nominal Ah, cycle count, temperatures, MOSFET states & balancing.
    """
    hdr = b"\x55\xaa\xeb\x90\x02"
    pos = frame.find(hdr)
    if pos == -1 or len(frame) - pos < 190:
        raise ValueError("Incomplete JK BLE Cell Info frame")
    f = frame[pos:]

    # Cell voltages start at byte 6: up to 24 uint16 LE values in mV
    cells: List[float] = []
    for i in range(24):
        mv = struct.unpack_from("<H", f, 6 + i * 2)[0]
        if 1500 <= mv <= 4600:
            cells.append(round(mv / 1000.0, 4))

    # Standard JK BLE v11/v14 offsets (little-endian)
    pack_v = struct.unpack_from("<I", f, 150)[0] / 1000.0 if len(f) > 154 else 0.0
    pack_i = struct.unpack_from("<i", f, 158)[0] / 1000.0 if len(f) > 162 else 0.0
    mos_temp = struct.unpack_from("<h", f, 144)[0] / 10.0 if len(f) > 146 else 0.0
    t1 = struct.unpack_from("<h", f, 162)[0] / 10.0 if len(f) > 164 else 0.0
    t2 = struct.unpack_from("<h", f, 164)[0] / 10.0 if len(f) > 166 else 0.0
    bal_curr = struct.unpack_from("<h", f, 170)[0] / 1000.0 if len(f) > 172 else 0.0
    soc = float(f[173]) if len(f) > 173 else 0.0
    rem_ah = struct.unpack_from("<I", f, 174)[0] / 1000.0 if len(f) > 178 else 0.0
    cap_ah = struct.unpack_from("<I", f, 178)[0] / 1000.0 if len(f) > 182 else 0.0
    cycles = struct.unpack_from("<I", f, 182)[0] if len(f) > 186 else 0
    chg_mos = bool(f[198]) if len(f) > 198 else True
    dis_mos = bool(f[199]) if len(f) > 199 else True

    temps = [round(t, 1) for t in (t1, t2) if -40.0 < t < 120.0]
    return {
        "cell_voltages": cells,
        "pack_voltage": round(pack_v, 2) if pack_v > 1.0 else round(sum(cells), 2),
        "pack_current": round(pack_i, 2),
        "soc": max(0.0, min(100.0, soc)),
        "remaining_ah": round(rem_ah, 1),
        "capacity_ah": round(cap_ah, 1),
        "cycles": int(cycles),
        "mos_temp_c": round(mos_temp, 1),
        "temperatures_c": temps,
        "charge_mos_on": chg_mos,
        "discharge_mos_on": dis_mos,
        "balancing": abs(bal_curr) > 0.05,
    }


def parse_jbd_basic_info(frame: bytes) -> Dict[str, Any]:
    """
    Parse JBD / Xiaoxiang / Overkill Solar BLE 0x03 Basic Info response:
    DD 03 00 <len> <total_v:u16/100> <curr:i16/100> <rem_ah:u16/100> <cap_ah:u16/100>
    <cycles:u16> <prod_date:u16> <bal_lo:u16> <bal_hi:u16> <prot:u16> <ver:u8>
    <soc:u8> <mos:u8> <cell_cnt:u8> <ntc_cnt:u8> <ntc_0:u16 ...>
    """
    pos = frame.find(b"\xdd\x03\x00")
    if pos == -1 or len(frame) - pos < 27:
        raise ValueError("Incomplete JBD Basic Info frame")
    f = frame[pos:]
    length = f[3]
    payload = f[4 : 4 + length]
    if len(payload) < 23:
        raise ValueError("Short JBD Basic Info payload")

    pack_v = struct.unpack_from(">H", payload, 0)[0] / 100.0
    pack_i = struct.unpack_from(">h", payload, 2)[0] / 100.0
    rem_ah = struct.unpack_from(">H", payload, 4)[0] / 100.0
    cap_ah = struct.unpack_from(">H", payload, 6)[0] / 100.0
    cycles = struct.unpack_from(">H", payload, 8)[0]
    bal_lo = struct.unpack_from(">H", payload, 12)[0]
    bal_hi = struct.unpack_from(">H", payload, 14)[0]
    prot_bits = struct.unpack_from(">H", payload, 16)[0]
    soc = float(payload[19])
    mos = payload[20]
    ntc_cnt = payload[22]

    temps: List[float] = []
    for i in range(min(ntc_cnt, 6)):
        off = 23 + i * 2
        if off + 2 <= len(payload):
            raw_k = struct.unpack_from(">H", payload, off)[0]
            c = round((raw_k - 2731) / 10.0, 1)
            if -40.0 < c < 120.0:
                temps.append(c)

    alarms: List[AlarmItem] = []
    prot_names = [
        ("JBD_COV", "fault", "Cell Over-Voltage"),
        ("JBD_CUV", "fault", "Cell Under-Voltage"),
        ("JBD_POV", "fault", "Pack Over-Voltage"),
        ("JBD_PUV", "fault", "Pack Under-Voltage"),
        ("JBD_COT", "fault", "Charge Over-Temp"),
        ("JBD_CUT", "warning", "Charge Under-Temp"),
        ("JBD_DOT", "fault", "Discharge Over-Temp"),
        ("JBD_DUT", "warning", "Discharge Under-Temp"),
        ("JBD_COC", "fault", "Charge Over-Current"),
        ("JBD_DOC", "fault", "Discharge Over-Current"),
        ("JBD_SC", "fault", "Short Circuit"),
    ]
    for bit_idx, (code, sev, desc) in enumerate(prot_names):
        if prot_bits & (1 << bit_idx):
            alarms.append(AlarmItem(code=code, severity=sev, description=desc))

    return {
        "pack_voltage": round(pack_v, 2),
        "pack_current": round(pack_i, 2),
        "remaining_ah": round(rem_ah, 1),
        "capacity_ah": round(cap_ah, 1),
        "cycles": int(cycles),
        "soc": max(0.0, min(100.0, soc)),
        "charge_mos_on": bool(mos & 0x01),
        "discharge_mos_on": bool(mos & 0x02),
        "balancing": (bal_lo | bal_hi) != 0,
        "temperatures_c": temps,
        "mos_temp_c": temps[0] if temps else 0.0,
        "alarms": alarms,
    }


def parse_jbd_cells(frame: bytes) -> List[float]:
    """Parse JBD / Xiaoxiang BLE 0x04 Cell Voltages response (DD 04 00 <len> <c1:u16 mV>...)."""
    pos = frame.find(b"\xdd\x04\x00")
    if pos == -1 or len(frame) - pos < 6:
        return []
    f = frame[pos:]
    length = f[3]
    payload = f[4 : 4 + length]
    cells: List[float] = []
    for i in range(0, len(payload) - 1, 2):
        mv = struct.unpack_from(">H", payload, i)[0]
        if 1500 <= mv <= 4600:
            cells.append(round(mv / 1000.0, 4))
    return cells


async def scan_ble_bms_devices(timeout: float = 6.0, adapter: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Scan nearby Bluetooth Low Energy devices, include unnamed BMS dongles (e.g. older Daly 40:16:*),
    preserve repeat-scan visibility on BlueZ 5.55, and sort strictly by strongest signal (RSSI) first.
    """
    if not BLEAK_AVAILABLE:
        raise RuntimeError("Bluetooth BLE library 'bleak' is not installed (run: pip install bleak)")

    seen: Dict[str, Tuple[Any, Any]] = {}

    def _on_detect(dev: Any, adv: Any) -> None:
        seen[dev.address] = (dev, adv)

    scanner_kwargs: Dict[str, Any] = {"detection_callback": _on_detect}
    if adapter and sys.platform.startswith("linux"):
        scanner_kwargs["adapter"] = str(adapter).strip()
    scanner = BleakScanner(**scanner_kwargs)
    await scanner.start()
    try:
        await asyncio.sleep(max(2.0, float(timeout)))
    finally:
        await scanner.stop()

    # Merge BlueZ's cached discovered_devices_and_advertisement_data so repeat scans never drop devices
    try:
        for addr, pair in (scanner.discovered_devices_and_advertisement_data or {}).items():
            if addr not in seen:
                seen[addr] = pair
    except Exception:
        pass

    results: List[Dict[str, Any]] = []
    for addr, (dev, adv) in seen.items():
        name = (getattr(dev, "name", None) or getattr(adv, "local_name", None) or "").strip()
        uuids = [u.lower() for u in (getattr(adv, "service_uuids", None) or [])]
        addr_up = str(addr or "").upper()
        is_likely_bms = (
            any(u in uuids for u in (JK_SERVICE_UUID, DALY_SERVICE_UUID, JBD_SERVICE_UUID))
            or addr_up.startswith("40:16:")
            or addr_up.startswith("40:17:")
            or addr_up.startswith("C8:47:8C:")
            or any(
                k in name.upper()
                for k in (
                    "JK-", "JK_", "JIKONG", "DALY", "DL-", "BMS", "JBD", "XIAOXIANG",
                    "OVERKILL", "LITIME", "REDODO", "POWERQUEEN", "SEPLOS", "SOK",
                    "ANT", "VICTRON", "SMART", "BATTERY", "LIFEPO", "SOLAR", "PYLON",
                )
            )
        )
        rssi_val = getattr(adv, "rssi", None)
        rssi = int(rssi_val) if rssi_val is not None else -100
        results.append({
            "address": addr,
            "name": name or f"Unnamed BLE ({addr[-8:]})",
            "rssi": rssi,
            "likely_bms": is_likely_bms,
            "is_likely_bms": is_likely_bms,
            "suggested_driver": guess_ble_driver_from_name(name, addr),
        })
    # Sort strictly by strongest signal first (closest devices at the top)
    results.sort(key=lambda x: -x["rssi"])
    return results


def get_ble_resets_today() -> int:
    """Return number of automatic Bluetooth service restarts performed today."""
    return _SHARED_BLE.get_resets_today()


def get_ble_next_reset_in_sec() -> Optional[int]:
    """Return seconds remaining until the next automatic BlueZ reset, or None if not awaiting reset."""
    return _SHARED_BLE.get_next_reset_in_sec()


def report_ble_bank_round(total_ble: int, connected_ble: int) -> bool:
    """Report a completed BLE bank poll round to trigger auto-recovery if all BLE packs drop offline."""
    return _SHARED_BLE.report_bank_round(total_ble, connected_ble)


def scan_ble_bms_devices_sync(timeout: float = 6.0, adapter: Optional[str] = None) -> List[Dict[str, Any]]:
    """Run BLE scan serialized on the shared BLE event loop with a hard timeout so it never collides with polling."""
    return _SHARED_BLE.run(
        scan_ble_bms_devices(timeout=timeout, adapter=adapter),
        timeout=max(15.0, float(timeout) + 10.0),
    )


class BluetoothBMSDriver(BMSDriver):
    """
    Round-Robin Bluetooth Low Energy (BLE) BMS driver for Raspberry Pi & Linux.
    Connects -> reads cell/pack telemetry -> immediately disconnects so:
      1. The user's phone BMS app can still connect between polls, AND
      2. A single Pi 4B can cleanly monitor 6+ Bluetooth battery packs without
         exceeding BLE simultaneous-connection limits.
    """

    def __init__(self, cfg: Dict[str, Any], protocol: str = "jk_ble", adapter: str = ""):
        self.cfg = cfg
        self.protocol = protocol.lower()
        self.driver_name = self.protocol
        self.adapter = str(adapter or cfg.get("ble_adapter") or "").strip()
        self.mac_address = str(cfg.get("port") or cfg.get("ble_address") or "").strip()
        self.name = str(cfg.get("name") or f"BLE BMS ({self.mac_address[-5:] or 'Unset'})")
        self.capacity_ah = float(cfg.get("capacity_ah", 280.0))
        self.cell_count = int(cfg.get("cell_count", 16))
        self.poll_interval_sec = max(5.0, float(cfg.get("ble_poll_interval_sec", 15.0)))
        self._last_poll_mono: float = 0.0
        self._last_success_mono: float = 0.0
        self._consecutive_failures: int = 0
        self._cached_tel: Optional[BMSTelemetry] = None
        self.paused_until_mono: float = 0.0

    def _client_kwargs(self, timeout: float) -> Dict[str, Any]:
        kw: Dict[str, Any] = {"timeout": timeout}
        if self.adapter and sys.platform.startswith("linux"):
            kw["adapter"] = self.adapter
        return kw

    def configure_round_robin(self, total_ble_packs: int, slot_index: int) -> None:
        """Auto-scale poll interval & stagger startup across multi-pack BLE banks to prevent BlueZ Busy (0x0a)."""
        n = max(1, int(total_ble_packs))
        base = max(15.0, float(self.cfg.get("ble_poll_interval_sec", 15.0)))
        self.poll_interval_sec = max(base, n * 10.0)
        # Stagger initial polls by 6s per pack so all packs don't hit BlueZ at once
        if slot_index > 0:
            self._last_poll_mono = time.monotonic() - self.poll_interval_sec + (slot_index * 6.0)

    def connect(self) -> None:
        # Round-robin driver connects on-demand during poll() and immediately releases
        pass

    def disconnect(self) -> None:
        pass

    def pause(self, seconds: float) -> None:
        self.paused_until_mono = time.monotonic() + max(0.0, seconds)

    def resume(self) -> None:
        self.paused_until_mono = 0.0
        self._last_poll_mono = 0.0

    def is_paused(self) -> bool:
        return time.monotonic() < self.paused_until_mono

    def pause_remaining_seconds(self) -> int:
        rem = self.paused_until_mono - time.monotonic()
        return max(0, int(rem))

    async def _poll_jk_ble(self) -> BMSTelemetry:
        buf = bytearray()
        done_ev = asyncio.Event()

        def _on_notify(_sender: Any, data: bytearray) -> None:
            buf.extend(data)
            pos = buf.find(b"\x55\xaa\xeb\x90\x02")
            if pos != -1 and len(buf) - pos >= 210:
                done_ev.set()

        client = BleakClient(self.mac_address, **self._client_kwargs(10.0))
        await client.connect()
        try:
            await client.start_notify(JK_CHAR_UUID, _on_notify)
            # Send Device Info (0x97) wake-up first — required by JK BLE firmwares before 0x96 replies
            await client.write_gatt_char(JK_CHAR_UUID, JK_BLE_REQ_DEVICE_INFO, response=False)
            await asyncio.sleep(0.6)
            await client.write_gatt_char(JK_CHAR_UUID, JK_BLE_REQ_CELL_INFO, response=False)
            try:
                await asyncio.wait_for(done_ev.wait(), timeout=4.5)
            except asyncio.TimeoutError:
                pass
            try:
                await client.stop_notify(JK_CHAR_UUID)
            except Exception:
                pass
            # Drain pause so in-flight 300-byte JK packets finish before disconnect (reduces BlueZ Busy 0x0a)
            await asyncio.sleep(0.8)
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=4.0)
            except Exception:
                pass

        parsed = parse_jk_ble_cell_info(bytes(buf))
        tel = BMSTelemetry(
            driver=self.driver_name,
            name=self.name,
            connected=True,
            pack_voltage=parsed["pack_voltage"],
            pack_current=parsed["pack_current"],
            soc=parsed["soc"],
            remaining_ah=parsed["remaining_ah"],
            capacity_ah=parsed["capacity_ah"] or self.capacity_ah,
            cycles=parsed["cycles"],
            charge_mos_on=parsed["charge_mos_on"],
            discharge_mos_on=parsed["discharge_mos_on"],
            balancing=parsed["balancing"],
            mos_temp_c=parsed["mos_temp_c"],
            temperatures_c=parsed["temperatures_c"],
            cell_voltages=parsed["cell_voltages"],
        )
        return tel

    async def _poll_daly_ble(self) -> BMSTelemetry:
        frames: List[bytes] = []

        def _on_notify(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            for i in range(0, len(raw), 13):
                chunk = raw[i : i + 13]
                if len(chunk) == 13 and chunk[0] == 0xA5:
                    frames.append(chunk)

        client = BleakClient(self.mac_address, **self._client_kwargs(8.0))
        await client.connect()
        try:
            await client.start_notify(DALY_NOTIFY_UUID, _on_notify)
            for cmd in (0x90, 0x92, 0x93, 0x94, 0x95, 0x96, 0x98):
                await client.write_gatt_char(DALY_WRITE_UUID, build_daly_request(cmd), response=False)
                await asyncio.sleep(0.22)
            await asyncio.sleep(0.3)
            try:
                await client.stop_notify(DALY_NOTIFY_UUID)
            except Exception:
                pass
            await asyncio.sleep(0.2)
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=4.0)
            except Exception:
                pass

        tel = BMSTelemetry(driver=self.driver_name, name=self.name, connected=False, capacity_ah=self.capacity_ah)
        cell_data_frames: List[bytes] = []
        fallback_92_temps: List[float] = []
        ntc_count: Optional[int] = None
        raw_96_payloads: List[bytes] = []
        for fr in frames:
            validated = validate_daly_frame(fr)
            if not validated:
                continue
            cmd, payload = validated
            if cmd == 0x90:
                soc_d = parse_daly_90(payload)
                tel.connected = True
                tel.pack_voltage = soc_d["pack_voltage"]
                tel.pack_current = soc_d["pack_current"]
                tel.soc = soc_d["soc"]
            elif cmd == 0x92:
                t_max = payload[0] - 40
                t_min = payload[2] - 40
                if -20 <= t_max <= 85:
                    fallback_92_temps.append(round(float(t_max), 1))
                if -20 <= t_min <= 85 and t_min != t_max:
                    fallback_92_temps.append(round(float(t_min), 1))
            elif cmd == 0x93:
                mos_d = parse_daly_93(payload)
                tel.charge_mos_on = mos_d["charge_mos_on"]
                tel.discharge_mos_on = mos_d["discharge_mos_on"]
                tel.remaining_ah = mos_d["remaining_ah"]
            elif cmd == 0x94:
                # 0x94 byte 1 = number of installed temperature sensors (NTC count)
                if 1 <= payload[1] <= 6:
                    ntc_count = int(payload[1])
            elif cmd == 0x95:
                cell_data_frames.append(payload)
            elif cmd == 0x96:
                raw_96_payloads.append(payload)
            elif cmd == 0x98:
                tel.alarms = parse_daly_98_alarms(payload)
        if raw_96_payloads:
            # Respect exact installed NTC sensor count from 0x94 so unplugged T2 pins never flash phantom readings
            p96 = raw_96_payloads[0]
            limit = ntc_count if ntc_count is not None else 2
            temps = [round(float(b - 40), 1) for b in p96[1 : 1 + limit] if 20 <= b <= 125]
            if temps:
                tel.temperatures_c = temps
                tel.mos_temp_c = temps[0]
        if not tel.temperatures_c and fallback_92_temps:
            tel.temperatures_c = fallback_92_temps
            tel.mos_temp_c = fallback_92_temps[0]
        if cell_data_frames:
            tel.cell_voltages = parse_daly_95_frames(cell_data_frames, self.cell_count)
        return tel

    async def _poll_jbd_ble(self) -> BMSTelemetry:
        buf = bytearray()

        def _on_notify(_sender: Any, data: bytearray) -> None:
            buf.extend(data)

        req_basic = bytes([0xDD, 0xA5, 0x03, 0x00, 0xFF, 0xFD, 0x77])
        req_cells = bytes([0xDD, 0xA5, 0x04, 0x00, 0xFF, 0xFC, 0x77])

        async with BleakClient(self.mac_address, **self._client_kwargs(8.0)) as client:
            await client.start_notify(JBD_NOTIFY_UUID, _on_notify)
            await client.write_gatt_char(JBD_WRITE_UUID, req_basic, response=False)
            await asyncio.sleep(0.5)
            await client.write_gatt_char(JBD_WRITE_UUID, req_cells, response=False)
            await asyncio.sleep(0.5)
            await client.stop_notify(JBD_NOTIFY_UUID)

        raw = bytes(buf)
        basic = parse_jbd_basic_info(raw)
        cells = parse_jbd_cells(raw)
        tel = BMSTelemetry(
            driver=self.driver_name,
            name=self.name,
            connected=True,
            pack_voltage=basic["pack_voltage"],
            pack_current=basic["pack_current"],
            soc=basic["soc"],
            remaining_ah=basic["remaining_ah"],
            capacity_ah=basic["capacity_ah"] or self.capacity_ah,
            cycles=basic["cycles"],
            charge_mos_on=basic["charge_mos_on"],
            discharge_mos_on=basic["discharge_mos_on"],
            balancing=basic["balancing"],
            mos_temp_c=basic["mos_temp_c"],
            temperatures_c=basic["temperatures_c"],
            cell_voltages=cells,
            alarms=basic["alarms"],
        )
        return tel

    def poll(
        self,
        inverter_batt_v: float = 52.0,
        inverter_batt_a: float = 0.0,
        inverter_soc: float = 75.0,
    ) -> BMSTelemetry:
        now = time.monotonic()
        if not BLEAK_AVAILABLE:
            return BMSTelemetry(
                driver=self.driver_name,
                name=self.name,
                connected=False,
                last_error="Bluetooth BLE library 'bleak' not installed (pip install bleak)",
            )
        if not self.mac_address:
            return BMSTelemetry(
                driver=self.driver_name,
                name=self.name,
                connected=False,
                last_error="No Bluetooth MAC address set — click Scan Bluetooth BMSs in Settings",
            )
        if now < self.paused_until_mono:
            rem = int(self.paused_until_mono - now)
            if self._cached_tel:
                out = self._cached_tel
                out.last_error = f"Bluetooth paused for phone app ({rem}s remaining)"
                return out
            return BMSTelemetry(
                driver=self.driver_name,
                name=self.name,
                connected=False,
                last_error=f"Bluetooth paused for phone app ({rem}s remaining)",
            )
        # Round-robin rate limit: return cached reading between BLE connect cycles so battery stays free!
        if self._cached_tel is not None and (now - self._last_poll_mono) < self.poll_interval_sec:
            return self._cached_tel

        self._last_poll_mono = now
        try:
            coro = (
                self._poll_daly_ble()
                if self.protocol == "daly_ble"
                else (self._poll_jbd_ble() if self.protocol == "jbd_ble" else self._poll_jk_ble())
            )
            tel = _SHARED_BLE.run(coro, timeout=18.0)
            self._cached_tel = tel
            self._last_success_mono = now
            self._consecutive_failures = 0
            return tel
        except Exception as exc:
            self._consecutive_failures += 1
            err_lines = str(exc).splitlines()
            short_err = (err_lines[0] if err_lines else type(exc).__name__)[:80]
            logger.warning(
                "BLE BMS %s (%s) poll failed (#%d): %s",
                self.name, self.mac_address, self._consecutive_failures, short_err,
            )
            # Clear any orphaned BlueZ zombie link on timeout or repeated "not found" so JK/Daly resumes advertising
            if sys.platform.startswith("linux") and (
                "Timeout" in short_err
                or ("not found" in short_err.lower() and self._consecutive_failures % 3 == 0)
            ):
                try:
                    subprocess.run(
                        ["bluetoothctl", "disconnect", self.mac_address],
                        timeout=4.0,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    pass
            # Hold last valid readings across brief transient BLE hiccups (scaled with multi-pack cycle time)
            # so dashboard & BMS tiles never flash 0% / 0A / 0mV during normal round-robin rotation.
            hold_window_sec = max(180.0, self.poll_interval_sec * 3.5)
            if (
                self._cached_tel is not None
                and self._consecutive_failures <= 3
                and (now - self._last_success_mono) < hold_window_sec
            ):
                return self._cached_tel
            return BMSTelemetry(
                driver=self.driver_name,
                name=self.name,
                connected=False,
                last_error=short_err or "BLE connection timed out",
            )
