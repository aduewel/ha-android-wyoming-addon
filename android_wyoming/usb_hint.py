#!/usr/bin/env python3
"""Detect Android phones on USB that are not visible through ADB.

A phone with USB debugging disabled still enumerates on USB (MTP/charge
mode), so it never shows up in ``adb devices``. This module scans sysfs and
classifies every USB device that looks like an Android phone against the
current adb state:

- ``ok``: visible in ``adb devices`` with state "device"
- ``unauthorized``: adb reports unauthorized/offline, or the device exposes
  an ADB interface but is not authorized (RSA prompt pending on the phone)
- ``no_adb_interface``: phone-like device without an ADB interface -
  USB debugging is almost certainly disabled

Detection is layered so that *any* Android phone is recognized, not just the
vendors in the curated list:

1. ``adb_interface`` - the device exposes an ADB interface (USB class ff,
   subclass 42). Works for every vendor, including custom ROMs and dev
   boards.
2. ``mtp_interface`` - the device exposes an MTP/PTP interface (USB class 06
   "Still Image", subclass 01). Every Android phone in "file transfer" or
   "photo (PTP)" mode has one, regardless of vendor.
3. ``vendor`` - the USB vendor ID belongs to a known Android manufacturer.
4. ``usb_strings`` - the manufacturer/product USB strings mention "android".

Each hint carries ``detected_via`` (the reasons) and ``confidence``:
"high" when a vendor/ADB/strings signal is present, "medium" for MTP-only
detection (a digital camera in PTP mode would also match).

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

# USB vendor IDs of common Android manufacturers (sysfs idVendor). This list
# is a convenience for charge-only mode (no MTP interface); the interface
# based detection below is the vendor-independent fallback.
ANDROID_VENDORS = {
    "18d1": "Google",
    "04e8": "Samsung",
    "0bb4": "HTC",
    "12d1": "Huawei",
    "3761": "Honor",
    "22b8": "Motorola / Lenovo",
    "17ef": "Lenovo",
    "2a70": "OnePlus",
    "2717": "Xiaomi",
    "22d9": "Oppo / Realme",
    "2d95": "Vivo",
    "0fce": "Sony",
    "0b05": "ASUS",
    "22d8": "LG",
}

# ADB interface: class ff (vendor specific), subclass 42, protocol 1.
_ADB_CLASS = "ff"
_ADB_SUBCLASS = "42"
# MTP/PTP interface: class 06 (Still Image), subclass 01. Every Android
# phone in file-transfer or PTP mode exposes this, whatever its vendor is.
_MTP_CLASS = "06"
_MTP_SUBCLASS = "01"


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


def _scan_interfaces(sysfs_root, dev_name):
    """Return (class, subclass, protocol) tuples for one device's interfaces.

    Interface entries are siblings of the device directory in sysfs and are
    named ``<dev>:<config>.<interface>`` (e.g. ``1-1:1.0``).
    """
    ifaces = []
    try:
        entries = os.listdir(sysfs_root)
    except OSError:
        return ifaces
    prefix = dev_name + ":"
    for entry in entries:
        if not entry.startswith(prefix):
            continue
        iface = os.path.join(sysfs_root, entry)
        if not os.path.isdir(iface):
            continue
        cls = _read(os.path.join(iface, "bInterfaceClass"))
        sub = _read(os.path.join(iface, "bInterfaceSubClass"))
        proto = _read(os.path.join(iface, "bInterfaceProtocol"))
        if cls:
            ifaces.append((cls, sub, proto))
    return ifaces


def _classify(vendor, ifaces, product, manufacturer, adb_states, serial):
    """Return (status, detected_via, confidence) or None when not phone-like."""
    has_adb = any(c == _ADB_CLASS and s == _ADB_SUBCLASS for c, s, _ in ifaces)
    has_mtp = any(c == _MTP_CLASS and s == _MTP_SUBCLASS for c, s, _ in ifaces)
    vendor_known = vendor in ANDROID_VENDORS
    strings_android = "android" in f"{product} {manufacturer}".lower()

    detected_via = []
    if vendor_known:
        detected_via.append("vendor")
    if has_adb:
        detected_via.append("adb_interface")
    if has_mtp:
        detected_via.append("mtp_interface")
    if strings_android:
        detected_via.append("usb_strings")
    if not detected_via:
        return None

    state = adb_states.get(serial)
    if state == "device":
        status = "ok"
    elif state in ("unauthorized", "offline") or has_adb:
        status = "unauthorized"
    else:
        status = "no_adb_interface"

    confidence = "high" if (vendor_known or has_adb or strings_android) else "medium"
    return status, detected_via, confidence


def scan(sysfs_root=USB_SYSFS, adb_states=None):
    """Return one hint dict per phone-like USB device."""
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
        result = _classify(
            vendor,
            _scan_interfaces(sysfs_root, name),
            _read(os.path.join(path, "product")),
            _read(os.path.join(path, "manufacturer")),
            adb_states,
            _read(os.path.join(path, "serial")),
        )
        if result is None:
            continue
        status, detected_via, confidence = result
        serial = _read(os.path.join(path, "serial"))
        hints.append(
            {
                "usb_id": f"{vendor}:{_read(os.path.join(path, 'idProduct'))}",
                "vendor": ANDROID_VENDORS.get(vendor, vendor),
                "product": _read(os.path.join(path, "product")),
                "manufacturer": _read(os.path.join(path, "manufacturer")),
                "serial": serial,
                "adb_interface": "adb_interface" in detected_via,
                "detected_via": detected_via,
                "confidence": confidence,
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
        if h.get("status") == "unauthorized":
            lines.append(
                f"{name}: connected but not authorized - confirm the "
                "'Allow USB debugging?' prompt on the phone"
            )
        elif h.get("confidence") == "medium":
            lines.append(
                f"{name}: USB device in MTP mode is not visible via ADB - "
                "if it is an Android phone, enable USB debugging"
            )
        else:
            lines.append(
                f"{name}: USB debugging appears to be OFF - enable it under "
                "Settings > System > Developer options > USB debugging"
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