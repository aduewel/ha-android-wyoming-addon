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

    def test_downsample_16k_and_format_report(self):
        # 24000 Hz -> 16000 Hz (2/3 samples)
        pcm_24k = b"\x00\x01" * 240
        pcm_16k = status_server._downsample_16k(pcm_24k, 24000)
        self.assertEqual(len(pcm_16k), 160 * 2)

        status = {
            "device": {"manufacturer": "Google", "model": "Pixel 8 Pro", "android": "17"},
            "stt_languages": ["de-DE", "en-US"],
            "tts_voices": [],
        }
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
        rep = status_server.format_compatibility_report(status, hw, results)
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
