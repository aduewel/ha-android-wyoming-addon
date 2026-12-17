#!/usr/bin/env python3
"""Detect Android phones on USB that are not visible through ADB.

A phone with USB debugging disabled still enumerates on USB (MTP / charge
mode), so it never shows up in ``adb devices``. This module scans sysfs for
known Android USB vendors (or any device exposing an ADB interface) and
classifies each one against the current adb state:

- ``ok``: visible in ``adb devices`` with state "device"
- ``unauthorized``: exposes an ADB interface but is not authorized/online
  (the RSA fingerprint prompt is pending on the phone)
- ``no_adb_interface``: known Android vendor without an ADB interface -
  USB debugging is almost certainly disabled

Usage:
    python3 usb_hint.py            # JSON: {"usb_hints": [...]}
    python3 usb_hint.py --summary  # one human-readable line per problem

The status server imports ``scan()`` to show the hints on its page; the
add-on watchdog calls this script to log them.
"""

import json
import os
import subprocess
import sys

USB_SYSFS = "/sys/bus/usb/devices"

# USB vendor IDs of common Android manufacturers (sysfs idVendor).
ANDROID_VENDORS = {
    "18d1": "Google",
    "04e8": "Samsung",
    "0bb4": "HTC",
    "2a70": "OnePlus",
    "2717": "Xiaomi",
    "22d8": "LG",
    "1949": "LG",
    "2d95": "Vivo",
}

# The ADB interface is class ff (vendor specific), subclass 42, protocol 1.
_ADB_CLASS = "ff"
_ADB_SUBCLASS = "42"


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _adb_states():
    """serial -> state from ``adb devices`` (empty when adb is unavailable)."""
    states = {}
    try:
        out = subprocess.run(
            ["adb", "devices"], capture_output=True, text=True, timeout=6
        ).stdout
    except Exception:
        return states
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            states[parts[0]] = parts[1]
    return states


def _has_adb_interface(sysfs_root, dev_name):
    """True when one of the device's interfaces is the ADB interface.

    Interface entries are siblings of the device directory in sysfs and are
    named ``<dev>:<config>.<interface>`` (e.g. ``1-1:1.0``).
    """
    try:
        entries = os.listdir(sysfs_root)
    except OSError:
        return False
    for entry in entries:
        if not entry.startswith(dev_name + ":"):
            continue
        iface = os.path.join(sysfs_root, entry)
        if not os.path.isdir(iface):
            continue
        if (
            _read(os.path.join(iface, "bInterfaceClass")) == _ADB_CLASS
            and _read(os.path.join(iface, "bInterfaceSubClass")) == _ADB_SUBCLASS
        ):
            return True
    return False


def scan(sysfs_root=USB_SYSFS, adb_states=None):
    """Return one hint dict per Android-ish USB device."""
    if adb_states is None:
        adb_states = _adb_states()
    hints = []
    try:
        entries = sorted(os.listdir(sysfs_root))
    except OSError:
        return hints
    for name in entries:
        path = os.path.join(sysfs_root, name)
        if not os.path.isdir(path):
            continue
        vendor = _read(os.path.join(path, "idVendor"))
        if not vendor:
            continue  # root hub or unreadable entry
        adb_iface = _has_adb_interface(sysfs_root, name)
        if vendor not in ANDROID_VENDORS and not adb_iface:
            continue
        product = _read(os.path.join(path, "product"))
        manufacturer = _read(os.path.join(path, "manufacturer"))
        serial = _read(os.path.join(path, "serial"))
        state = adb_states.get(serial)
        if state == "device":
            status = "ok"
        elif adb_iface:
            status = "unauthorized"
        else:
            status = "no_adb_interface"
        hints.append(
            {
                "usb_id": f"{vendor}:{_read(os.path.join(path, 'idProduct'))}",
                "vendor": ANDROID_VENDORS.get(vendor, vendor),
                "product": product,
                "manufacturer": manufacturer,
                "serial": serial,
                "adb_interface": adb_iface,
                "status": status,
            }
        )
    return hints


def summarize(hints):
    """Human-readable action lines for devices that are not usable via ADB."""
    lines = []
    for h in hints:
        if h.get("status") == "ok":
            continue
        name = h.get("product") or h.get("vendor") or h.get("usb_id") or "Android device"
        if h.get("status") == "no_adb_interface":
            lines.append(
                f"{name}: USB debugging appears to be OFF - enable it under "
                "Settings > System > Developer options > USB debugging"
            )
        else:
            lines.append(
                f"{name}: connected but not authorized - confirm the "
                "'Allow USB debugging?' prompt on the phone"
            )
    return lines


def main():
    hints = scan()
    if "--summary" in sys.argv:
        for line in summarize(hints):
            print(line)
    else:
        print(json.dumps({"usb_hints": hints}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())