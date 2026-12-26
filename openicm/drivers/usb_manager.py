from __future__ import annotations

import glob
import logging
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("openicm.usb")

# Linux ioctl constant: USBDEVFS_RESET = _IO('U', 20) = (ord('U') << 8) | 20
USBDEVFS_RESET = 0x5514


def list_candidate_ports() -> List[Tuple[str, str]]:
    """
    Return candidate (port_path, transport) tuples on the host OS.
    On Linux/Raspberry Pi: /dev/ttyUSB*, /dev/ttyACM*, /dev/hidraw*
    On Windows: COM ports discovered via pyserial.tools.list_ports.
    """
    candidates: List[Tuple[str, str]] = []
    if sys.platform.startswith("linux"):
        for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*"):
            for p in sorted(glob.glob(pattern)):
                candidates.append((p, "serial"))
        for p in sorted(glob.glob("/dev/hidraw*")):
            candidates.append((p, "hidraw"))
    else:
        try:
            from serial.tools import list_ports

            for info in list_ports.comports():
                candidates.append((info.device, "serial"))
        except Exception:
            pass
    return candidates


def resolve_linux_usb_devpath(port_path: str) -> Optional[str]:
    """
    Given a Linux /dev/ttyUSBx, /dev/ttyACMx, /dev/hidrawX, or /dev/serial/by-path/... symlink,
    walk sysfs upwards to find its parent USB device's /dev/bus/usb/<bus>/<dev> node.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        real_dev = os.path.realpath(port_path)
        dev_name = os.path.basename(real_dev)
        if dev_name.startswith(("ttyUSB", "ttyACM")):
            sys_path = Path(f"/sys/class/tty/{dev_name}/device")
        elif dev_name.startswith("hidraw"):
            sys_path = Path(f"/sys/class/hidraw/{dev_name}/device")
        else:
            return None

        cur = sys_path.resolve()
        for _ in range(8):
            busnum_f = cur / "busnum"
            devnum_f = cur / "devnum"
            if busnum_f.exists() and devnum_f.exists():
                bus = int(busnum_f.read_text().strip())
                dev = int(devnum_f.read_text().strip())
                return f"/dev/bus/usb/{bus:03d}/{dev:03d}"
            if cur.parent == cur:
                break
            cur = cur.parent
    except Exception as exc:
        logger.debug("Could not resolve USB devpath for %s: %s", port_path, exc)
    return None


def reset_usb_device_by_port(port_path: str) -> Tuple[bool, str]:
    """
    Perform a targeted Linux USBDEVFS_RESET ioctl on the USB device backing port_path.
    Does not require any external compiled C binary (replaces legacy 'usbreset').
    """
    if not sys.platform.startswith("linux"):
        return False, "USBDEVFS_RESET is only supported on Linux / Raspberry Pi"

    usb_dev = resolve_linux_usb_devpath(port_path)
    if not usb_dev:
        return False, f"Could not resolve sysfs USB bus/dev for {port_path}"

    try:
        import fcntl

        fd = os.open(usb_dev, os.O_WRONLY)
        try:
            fcntl.ioctl(fd, USBDEVFS_RESET, 0)
        finally:
            os.close(fd)
        logger.info("Issued USBDEVFS_RESET on %s (for %s)", usb_dev, port_path)
        time.sleep(2.0)  # Give Linux kernel time to re-enumerate the device
        return True, f"USB reset succeeded on {usb_dev}"
    except PermissionError:
        return False, f"Permission denied resetting {usb_dev} (ensure udev rule / plugdev group is installed)"
    except Exception as exc:
        return False, f"USB reset failed on {usb_dev}: {exc}"


def match_inverters_by_serial(
    configured_inverters: List[Dict],
    discovered_map: Dict[str, Tuple[str, str]],
) -> Dict[int, Tuple[str, str]]:
    """
    Pure helper that maps configured inverter IDs -> (port, transport) using discovered
    {serial_number: (port, transport)} bindings.

    1. First pass: exact match on pinned `serial_number` (guarantees Inverter #1 always stays
       Inverter #1 regardless of which /dev/ttyUSB* or /dev/hidraw* Linux assigned!).
    2. Second pass: for unpinned inverters, keep their configured port if not already claimed
       by a pinned inverter.
    """
    assignments: Dict[int, Tuple[str, str]] = {}
    claimed_ports = set()

    # Pass 1: Pinned serial numbers
    for cfg in configured_inverters:
        inv_id = int(cfg.get("id", 1))
        pinned_sn = str(cfg.get("serial_number") or "").strip()
        if pinned_sn and pinned_sn in discovered_map:
            port, transport = discovered_map[pinned_sn]
            assignments[inv_id] = (port, transport)
            claimed_ports.add(port)

    # Pass 2: Unpinned inverters fall back to configured port if free
    for cfg in configured_inverters:
        inv_id = int(cfg.get("id", 1))
        if inv_id in assignments:
            continue
        cfg_port = str(cfg.get("port") or "").strip()
        cfg_transport = str(cfg.get("transport") or "serial")
        if cfg_port and cfg_port not in claimed_ports:
            assignments[inv_id] = (cfg_port, cfg_transport)
            claimed_ports.add(cfg_port)

    return assignments
