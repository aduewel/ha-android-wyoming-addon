import importlib.util
import pathlib
import unittest
from unittest import mock

_MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "status-server.py"
_SPEC = importlib.util.spec_from_file_location("status_server", _MODULE_PATH)
status_server = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(status_server)


class StatusServerTest(unittest.TestCase):
    def test_collect_connected_device_and_voices(self):
        adb_map = {
            ("get-state",): "device",
            ("shell", "getprop", "ro.product.model"): "Pixel 8 Pro",
            ("shell", "getprop", "ro.product.manufacturer"): "Google",
            ("shell", "getprop", "ro.build.version.release"): "17",
            ("shell", "getprop", "ro.build.display.id"): "BP1A",
            ("get-serialno",): "42220DLJG002KD",
        }
        stt_info = {
            "asr": [{"models": [{"languages": ["de-DE", "en-US", "de-DE"]}]}]
        }
        tts_info = {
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

        with mock.patch.object(
            status_server, "_adb", side_effect=lambda *args: adb_map.get(args, "")
        ), mock.patch.object(
            status_server,
            "_describe",
            side_effect=lambda port: stt_info if port == status_server.STT_PORT else tts_info,
        ):
            res = status_server.collect()

        self.assertTrue(res["device_connected"])
        self.assertEqual(res["device"]["model"], "Pixel 8 Pro")
        self.assertTrue(res["stt_up"])
        self.assertTrue(res["tts_up"])
        self.assertEqual(res["stt_languages"], ["de-DE", "en-US"])
        self.assertEqual(len(res["tts_voices"]), 1)
        self.assertEqual(res["tts_voices"][0]["name"], "German (Germany) (deb)")
        self.assertEqual(res["tts_voices"][0]["lang"], "de-DE")

        html_out = status_server.render_html(res)
        self.assertIn("Pixel 8 Pro", html_out)
        self.assertIn("German (Germany) (deb)", html_out)

    def test_collect_disconnected_device(self):
        with mock.patch.object(status_server, "_adb", return_value=""), mock.patch.object(
            status_server, "_describe", return_value=None
        ):
            res = status_server.collect()

        self.assertFalse(res["device_connected"])
        self.assertFalse(res["stt_up"])
        self.assertFalse(res["tts_up"])
        self.assertEqual(res["stt_languages"], [])
        self.assertEqual(res["tts_voices"], [])


if __name__ == "__main__":
    unittest.main()
