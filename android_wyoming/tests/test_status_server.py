import importlib.util
import pathlib
import sys
import unittest
from unittest import mock

_MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "status-server.py"
# status-server.py imports sibling modules (usb_hint): make them importable
# regardless of the working directory `unittest discover` runs from.
sys.path.insert(0, str(_MODULE_PATH.parent))
_SPEC = importlib.util.spec_from_file_location("status_server", _MODULE_PATH)
status_server = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(status_server)

REGISTRY = [
    {"serial": "AAA", "model": "Pixel 8 Pro", "stt_port": 25300, "tts_port": 25200},
    {"serial": "BBB", "model": "Pixel 6", "stt_port": 25301, "tts_port": 25201},
]

STT_INFO_A = {"asr": [{"models": [{"languages": ["de-DE", "en-US", "de-DE"]}]}]}
TTS_INFO_A = {
    "tts": [
        {
            "voices": [
                {
                    "name": "de-de-x-deb-local",
                    "description": "German (Germany) (deb)",
                    "languages": ["de-DE"],
                    "quality": 400,
                    "installed": True,
                },
                {
                    "name": "not-installed-voice",
                    "languages": ["fr-FR"],
                    "installed": False,
                },
            ]
        }
    ]
}
STT_INFO_B = {"asr": [{"models": [{"languages": ["de-DE", "fr-FR"]}]}]}
TTS_INFO_B = {"tts": [{"voices": [{"name": "fr-fr-x-mlf-local", "languages": ["fr-FR"]}]}]}

DEVICES_BY_PORT = {
    25300: STT_INFO_A,
    25200: TTS_INFO_A,
    25301: STT_INFO_B,
    25201: TTS_INFO_B,
    status_server.STT_PORT: {"asr": STT_INFO_A["asr"]},
    status_server.TTS_PORT: {"tts": TTS_INFO_A["tts"]},
}

ADB_MAP = {
    ("AAA", "shell", "getprop", "ro.product.model"): "Pixel 8 Pro",
    ("AAA", "shell", "getprop", "ro.product.manufacturer"): "Google",
    ("AAA", "shell", "getprop", "ro.build.version.release"): "17",
    ("AAA", "shell", "getprop", "ro.build.display.id"): "BP1A",
    ("BBB", "shell", "getprop", "ro.product.model"): "Pixel 6",
    ("BBB", "shell", "getprop", "ro.product.manufacturer"): "Google",
    ("BBB", "shell", "getprop", "ro.build.version.release"): "15",
    ("BBB", "shell", "getprop", "ro.build.display.id"): "AP2A",
}


class StatusServerTest(unittest.TestCase):
    def test_collect_multi_device(self):
        router_state = {"AAA": {"stt_busy": 1, "tts_busy": 0}}
        with mock.patch.object(status_server, "_read_registry", return_value=REGISTRY), \
             mock.patch.object(status_server, "_read_router_state", return_value=router_state), \
             mock.patch.object(
                 status_server, "_adb", side_effect=lambda serial, *args: ADB_MAP.get((serial, *args), "")
             ), \
             mock.patch.object(
                 status_server, "_describe", side_effect=lambda port: DEVICES_BY_PORT.get(port)
             ), \
             mock.patch.object(status_server.usb_hint, "scan", return_value=[]):
            res = status_server.collect()

        # Two device cards with per-device state.
        self.assertEqual(len(res["devices"]), 2)
        dev_a = next(d for d in res["devices"] if d["serial"] == "AAA")
        dev_b = next(d for d in res["devices"] if d["serial"] == "BBB")
        self.assertEqual(dev_a["model"], "Pixel 8 Pro")
        self.assertTrue(dev_a["stt_up"])
        self.assertTrue(dev_a["tts_up"])
        self.assertEqual(dev_a["stt_busy"], 1)  # busy state mirrored from router
        self.assertEqual(dev_b["stt_busy"], 0)
        self.assertEqual(dev_b["stt_languages"], ["de-DE", "fr-FR"])
        self.assertEqual(len(dev_a["tts_voices"]), 1)  # uninstalled voice skipped

        # Aggregated languages deduplicated across devices.
        self.assertEqual(res["stt_languages"], ["de-DE", "en-US", "fr-FR"])
        self.assertTrue(res["stt_up"])
        self.assertTrue(res["tts_up"])

        html_out = status_server.render_html(res)
        self.assertIn("Pixel 8 Pro", html_out)
        self.assertIn("Pixel 6", html_out)
        self.assertIn("German (Germany) (deb)", html_out)
        self.assertIn("busy", html_out)
        self.assertIn("idle", html_out)
        self.assertIn("2 Android device(s) connected", html_out)

    def test_collect_no_devices(self):
        with mock.patch.object(status_server, "_read_registry", return_value=[]), \
             mock.patch.object(status_server, "_read_router_state", return_value={}), \
             mock.patch.object(status_server, "_adb", return_value=""), \
             mock.patch.object(status_server, "_describe", return_value=None), \
             mock.patch.object(status_server.usb_hint, "scan", return_value=[]):
            res = status_server.collect()

        self.assertEqual(res["devices"], [])
        self.assertFalse(res["stt_up"])
        self.assertFalse(res["tts_up"])
        self.assertEqual(res["stt_languages"], [])
        self.assertEqual(res["tts_voices"], [])
        self.assertIn("No device connected", status_server.render_html(res))

    def test_run_benchmark_enriches_device_props(self):
        # The registry only carries serial/model/ports. The compatibility
        # report needs manufacturer + Android version, which must be filled
        # from adb getprop instead of staying absent ("?").
        captured = []

        def fake_benchmark_device(device):
            captured.append(device)
            return {"markdown_row": "| row |", "body": "b", "github_issue_url": "u"}

        with mock.patch.object(status_server, "_read_registry", return_value=REGISTRY[:1]), \
             mock.patch.object(status_server, "_describe", side_effect=lambda port: DEVICES_BY_PORT.get(port)), \
             mock.patch.object(status_server, "_adb", side_effect=lambda serial, *args: ADB_MAP.get((serial, *args), "")), \
             mock.patch.object(status_server, "_benchmark_device", side_effect=fake_benchmark_device):
            status_server.run_benchmark()

        dev = captured[0]
        self.assertEqual(dev["android"], "17")
        self.assertEqual(dev["manufacturer"], "Google")
        self.assertEqual(dev["model"], "Pixel 8 Pro")
        self.assertEqual(dev["stt_languages"], ["de-DE", "en-US"])

    def test_run_benchmark_keeps_registry_model_when_getprop_fails(self):
        # A momentarily unreachable device must not lose its registry model.
        captured = []

        def fake_benchmark_device(device):
            captured.append(device)
            return {"markdown_row": "| row |", "body": "b", "github_issue_url": "u"}

        with mock.patch.object(status_server, "_read_registry", return_value=REGISTRY[:1]), \
             mock.patch.object(status_server, "_describe", side_effect=lambda port: DEVICES_BY_PORT.get(port)), \
             mock.patch.object(status_server, "_adb", return_value=""), \
             mock.patch.object(status_server, "_benchmark_device", side_effect=fake_benchmark_device):
            status_server.run_benchmark()

        dev = captured[0]
        self.assertEqual(dev["model"], "Pixel 8 Pro")  # registry value preserved
        self.assertNotIn("android", dev)  # no getprop -> absent -> "?" in report

    def test_downsample_16k_and_format_report(self):
        # 24000 Hz -> 16000 Hz (2/3 samples)
        pcm_24k = b"\x00\x01" * 240
        pcm_16k = status_server._downsample_16k(pcm_24k, 24000)
        self.assertEqual(len(pcm_16k), 160 * 2)

        device = {"manufacturer": "Google", "model": "Pixel 8 Pro", "android": "17"}
        hw = {"soc": "gs301", "ram_gb": 12.0, "app_ram_mb": 42.5, "tts_version": "googletts-1.0"}
        results = [
            {
                "language": "de-DE",
                "voice": "de-de-x-deb-local",
                "tts_ok": True,
                "tts_ttfb_ms": 180,
                "tts_total_ms": 320,
                "tts_rate": 24000,
                "tts_chunks": 12,
                "tts_dups": 0,
                "stt_ok": True,
                "stt_ms": 210,
                "stt_transcript": "Hallo",
            },
            {
                "language": "en-US",
                "voice": "en-us-x-tpf-local",
                "tts_ok": True,
                "tts_ttfb_ms": 160,
                "tts_total_ms": 280,
                "tts_rate": 24000,
                "tts_chunks": 10,
                "tts_dups": 0,
                "stt_ok": True,
                "stt_ms": 190,
                "stt_transcript": "Hello",
            },
        ]
        rep = status_server.format_compatibility_report(device, hw, results)
        self.assertIn("**Google Pixel 8 Pro**", rep["markdown_row"])
        self.assertIn("Working (de-DE 210 ms, en-US 190 ms)", rep["markdown_row"])
        self.assertIn("Working (24000 Hz, avg 300 ms, 0 dups)", rep["markdown_row"])
        self.assertTrue(
            rep["github_issue_url"].startswith(
                "https://github.com/aduewel/ha-android-wyoming-addon/issues/new?"
            )
        )


if __name__ == "__main__":
    unittest.main()
