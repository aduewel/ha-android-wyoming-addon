import importlib.util
import os
import pathlib
import tempfile
import unittest

_HERE = pathlib.Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("usb_hint", _HERE / "usb_hint.py")
usb_hint = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(usb_hint)


def _write(path, content):
    with open(path, "w", encoding="utf-8") as f:
        f.write(content + "\n")


def make_sysfs(root, devices):
    """Create a fake /sys/bus/usb/devices tree.

    devices: list of dicts with keys name, idVendor, idProduct, product,
    manufacturer, serial and interfaces (list of (class, subclass, protocol)
    tuples). Interface entries are siblings named ``<name>:<i>.0``.
    """
    for dev in devices:
        dev_path = os.path.join(root, dev["name"])
        os.makedirs(dev_path, exist_ok=True)
        _write(os.path.join(dev_path, "idVendor"), dev["idVendor"])
        _write(os.path.join(dev_path, "idProduct"), dev["idProduct"])
        _write(os.path.join(dev_path, "product"), dev.get("product", ""))
        _write(os.path.join(dev_path, "manufacturer"), dev.get("manufacturer", ""))
        _write(os.path.join(dev_path, "serial"), dev.get("serial", ""))
        for i, (cls, sub, proto) in enumerate(dev.get("interfaces", [])):
            iface = os.path.join(root, f"{dev['name']}:{i}.0")
            os.makedirs(iface, exist_ok=True)
            _write(os.path.join(iface, "bInterfaceClass"), cls)
            _write(os.path.join(iface, "bInterfaceSubClass"), sub)
            _write(os.path.join(iface, "bInterfaceProtocol"), proto)


# Real-world USB interface descriptors:
# ADB: class ff, subclass 42, protocol 1.
ADB_IFACE = ("ff", "42", "01")
# MTP/PTP: class 06 (Still Image), subclass 01, protocol 1.
MTP_IFACE = ("06", "01", "01")
# Mass storage (card readers etc.): class 08.
STORAGE_IFACE = ("08", "06", "50")


class ScanTest(unittest.TestCase):
    def scan(self, devices, adb_states):
        with tempfile.TemporaryDirectory() as tmp:
            make_sysfs(tmp, devices)
            return usb_hint.scan(sysfs_root=tmp, adb_states=adb_states)

    def test_mtp_only_phone_is_flagged_no_adb_interface(self):
        # Regression: a phone with USB debugging off enumerates on USB (MTP)
        # but never appears in adb devices - it must be reported.
        hints = self.scan(
            [
                {
                    "name": "1-1",
                    "idVendor": "18d1",
                    "idProduct": "4ee1",
                    "product": "Pixel 10",
                    "manufacturer": "Google, Inc.",
                    "serial": "ABC123",
                    "interfaces": [MTP_IFACE],
                }
            ],
            adb_states={},  # nothing visible in adb
        )
        self.assertEqual(len(hints), 1)
        h = hints[0]
        self.assertEqual(h["status"], "no_adb_interface")
        self.assertEqual(h["vendor"], "Google")
        self.assertEqual(h["product"], "Pixel 10")
        self.assertFalse(h["adb_interface"])
        self.assertEqual(h["confidence"], "high")
        self.assertIn("vendor", h["detected_via"])
        self.assertIn("mtp_interface", h["detected_via"])

    def test_unknown_vendor_mtp_phone_detected_medium_confidence(self):
        # Vendor-independent detection: any phone in file-transfer mode has
        # an MTP interface (class 06/01), whatever its vendor ID is.
        hints = self.scan(
            [
                {
                    "name": "4-1",
                    "idVendor": "9999",
                    "idProduct": "0001",
                    "product": "MysteryPhone",
                    "serial": "XYZ789",
                    "interfaces": [MTP_IFACE],
                }
            ],
            adb_states={},
        )
        self.assertEqual(len(hints), 1)
        h = hints[0]
        self.assertEqual(h["status"], "no_adb_interface")
        self.assertEqual(h["confidence"], "medium")
        self.assertEqual(h["detected_via"], ["mtp_interface"])

    def test_usb_strings_mentioning_android_are_detected(self):
        hints = self.scan(
            [
                {
                    "name": "4-2",
                    "idVendor": "8888",
                    "idProduct": "0002",
                    "product": "Android Device",
                    "manufacturer": "Some Brand",
                    "serial": "STR1",
                    "interfaces": [],
                }
            ],
            adb_states={},
        )
        self.assertEqual(len(hints), 1)
        h = hints[0]
        self.assertEqual(h["status"], "no_adb_interface")
        self.assertEqual(h["confidence"], "high")
        self.assertIn("usb_strings", h["detected_via"])

    def test_adb_interface_but_not_authorized(self):
        hints = self.scan(
            [
                {
                    "name": "1-1",
                    "idVendor": "18d1",
                    "idProduct": "4ed7",
                    "product": "Pixel 10",
                    "serial": "ABC123",
                    "interfaces": [MTP_IFACE, ADB_IFACE],
                }
            ],
            adb_states={},  # has the adb interface but is not in "device" state
        )
        self.assertEqual(hints[0]["status"], "unauthorized")
        self.assertTrue(hints[0]["adb_interface"])

    def test_adb_reports_unauthorized_even_without_interface_scan_hit(self):
        hints = self.scan(
            [
                {
                    "name": "1-2",
                    "idVendor": "18d1",
                    "idProduct": "4ee1",
                    "product": "Pixel 10",
                    "serial": "ABC123",
                    "interfaces": [MTP_IFACE],
                }
            ],
            adb_states={"ABC123": "unauthorized"},
        )
        self.assertEqual(hints[0]["status"], "unauthorized")

    def test_authorized_phone_is_ok(self):
        hints = self.scan(
            [
                {
                    "name": "1-1",
                    "idVendor": "18d1",
                    "idProduct": "4ed7",
                    "product": "Pixel 8 Pro",
                    "serial": "42220DLJG002KD",
                    "interfaces": [MTP_IFACE, ADB_IFACE],
                }
            ],
            adb_states={"42220DLJG002KD": "device"},
        )
        self.assertEqual(hints[0]["status"], "ok")

    def test_non_android_devices_are_skipped(self):
        hints = self.scan(
            [
                {  # root hub / xHCI controller
                    "name": "usb1",
                    "idVendor": "1d6b",
                    "idProduct": "0003",
                    "interfaces": [],
                },
                {  # card reader: mass storage, no MTP/ADB, unknown vendor
                    "name": "2-1",
                    "idVendor": "ffff",
                    "idProduct": "0001",
                    "interfaces": [STORAGE_IFACE],
                },
            ],
            adb_states={},
        )
        self.assertEqual(hints, [])

    def test_unknown_vendor_with_adb_interface_is_reported(self):
        hints = self.scan(
            [
                {
                    "name": "3-1",
                    "idVendor": "9999",
                    "idProduct": "0001",
                    "product": "Custom Board",
                    "serial": "XYZ",
                    "interfaces": [ADB_IFACE],
                }
            ],
            adb_states={},
        )
        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0]["status"], "unauthorized")
        self.assertEqual(hints[0]["confidence"], "high")

    def test_missing_sysfs_root_returns_empty(self):
        hints = usb_hint.scan(sysfs_root="/nonexistent-sysfs", adb_states={})
        self.assertEqual(hints, [])


class SummarizeTest(unittest.TestCase):
    def test_summary_mentions_action_for_each_problem(self):
        hints = [
            {"status": "ok", "product": "Pixel 8 Pro"},
            {
                "status": "no_adb_interface",
                "confidence": "high",
                "product": "Pixel 10",
                "vendor": "Google",
            },
            {
                "status": "no_adb_interface",
                "confidence": "medium",
                "product": "",
                "vendor": "Samsung",
            },
            {"status": "unauthorized", "product": "", "vendor": "Sony"},
        ]
        lines = usb_hint.summarize(hints)
        self.assertEqual(len(lines), 3)
        self.assertIn("Pixel 10", lines[0])
        self.assertIn("USB debugging", lines[0])
        self.assertIn("Samsung", lines[1])
        self.assertIn("MTP mode", lines[1])  # medium confidence: softer wording
        self.assertIn("Sony", lines[2])
        self.assertIn("authorized", lines[2])


if __name__ == "__main__":
    unittest.main()