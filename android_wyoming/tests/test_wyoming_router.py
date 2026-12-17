import importlib.util
import pathlib
import tempfile
import threading
import time
import unittest

_MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "wyoming-router.py"
_SPEC = importlib.util.spec_from_file_location("wyoming_router", _MODULE_PATH)
wyoming_router = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(wyoming_router)


class FakeSocket:
    """Minimal socket double: canned incoming bytes, recorded outgoing bytes."""

    def __init__(self, incoming=b""):
        self.incoming = bytearray(incoming)
        self.sent = bytearray()
        self.closed = False
        self.shutdowns = []

    def sendall(self, data):
        self.sent.extend(data)

    def recv(self, n):
        if self.incoming:
            chunk = bytes(self.incoming[:n])
            del self.incoming[:n]
            return chunk
        return b""

    def close(self):
        self.closed = True

    def shutdown(self, how):
        self.shutdowns.append(how)


def frame(etype, data=None, payload=b""):
    import json

    d = json.dumps(data or {}).encode("utf-8")
    meta = {"type": etype, "version": "1.0.0", "data_length": len(d)}
    if payload:
        meta["payload_length"] = len(payload)
    return (json.dumps(meta) + "\n").encode("utf-8") + d + payload


def make_router(devices_spec, state_path=None):
    """Build a Router with pre-populated, healthy devices (no probing)."""
    router = wyoming_router.Router(
        registry_path="/nonexistent-registry",
        state_path=state_path or "/nonexistent-state",
    )
    for serial, model, stt_port, tts_port, langs, voices in devices_spec:
        dev = wyoming_router.Device(serial, model, stt_port, tts_port)
        dev.healthy_stt = bool(langs)
        dev.healthy_tts = bool(voices)
        dev.stt_languages = list(langs)
        dev.tts_voices = [{"name": v, "languages": [v.split("-x-")[0]]} for v in voices]
        dev.checked_at = time.monotonic()  # fresh: no re-probe during tests
        router.devices[serial] = dev
    return router


class DescribeAggregationTest(unittest.TestCase):
    def test_aggregate_dedups_languages_and_merges_voices(self):
        router = make_router(
            [
                (
                    "AAA",
                    "Pixel 8 Pro",
                    25300,
                    25200,
                    ["de-DE", "en-US"],
                    ["de-de-x-deb-local"],
                ),
                (
                    "BBB",
                    "Pixel 6",
                    25301,
                    25201,
                    ["de-DE", "fr-FR"],
                    ["de-de-x-deb-local", "fr-fr-x-mlf-local"],
                ),
            ]
        )
        info = router.aggregate_info()

        asr_langs = info["asr"][0]["models"][0]["languages"]
        self.assertEqual(asr_langs, ["de-DE", "en-US", "fr-FR"])
        voice_names = [v["name"] for v in info["tts"][0]["voices"]]
        self.assertEqual(voice_names, ["de-de-x-deb-local", "fr-fr-x-mlf-local"])
        # Every voice carries an attribution (wyoming library requirement).
        for v in info["tts"][0]["voices"]:
            self.assertIn("attribution", v)

    def test_aggregate_empty_without_devices(self):
        router = make_router([])
        info = router.aggregate_info()
        self.assertNotIn("asr", info)
        self.assertNotIn("tts", info)


class RoutingTest(unittest.TestCase):
    def test_transcribe_routes_to_language_matching_device(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["en-US"], []),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["de-DE"], []),
            ]
        )
        dev = router.pick_device("stt", language="de-DE")
        self.assertIsNotNone(dev)
        self.assertEqual(dev.serial, "BBB")

    def test_transcribe_prefix_match(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["de-AT"], []),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["en-US"], []),
            ]
        )
        dev = router.pick_device("stt", language="de-DE")
        self.assertEqual(dev.serial, "AAA")

    def test_synthesize_routes_to_voice_matching_device(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, [], ["en-us-x-tpf-local"]),
                ("BBB", "Pixel 8 Pro", 25301, 25201, [], ["de-de-x-deb-local"]),
            ]
        )
        dev = router.pick_device("tts", voice="de-de-x-deb-local")
        self.assertEqual(dev.serial, "BBB")

    def test_fallback_to_any_healthy_device(self):
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["en-US"], ["en-us-x-tpf-local"])]
        )
        # Unknown language/voice: still route somewhere instead of failing.
        self.assertEqual(router.pick_device("stt", language="xx-XX").serial, "AAA")
        self.assertEqual(
            router.pick_device("tts", voice="unknown-voice").serial, "AAA"
        )

    def test_no_eligible_device(self):
        router = make_router([])
        self.assertIsNone(router.pick_device("stt", language="de-DE"))


class BusyQueuingTest(unittest.TestCase):
    def test_queues_until_device_becomes_idle(self):
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])]
        )
        dev = router.devices["AAA"]
        dev.inc("stt")  # simulate an active session

        original_timeout = wyoming_router.QUEUE_TIMEOUT
        wyoming_router.QUEUE_TIMEOUT = 5.0
        try:
            def release():
                time.sleep(0.3)
                dev.dec("stt")

            threading.Thread(target=release, daemon=True).start()
            picked = router.pick_device("stt", language="de-DE")
            self.assertEqual(picked.serial, "AAA")
        finally:
            wyoming_router.QUEUE_TIMEOUT = original_timeout

    def test_queue_timeout_returns_none(self):
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])]
        )
        router.devices["AAA"].inc("stt")
        original_timeout = wyoming_router.QUEUE_TIMEOUT
        wyoming_router.QUEUE_TIMEOUT = 0.4
        try:
            self.assertIsNone(router.pick_device("stt", language="de-DE"))
        finally:
            wyoming_router.QUEUE_TIMEOUT = original_timeout

    def test_prefers_idle_over_busy_device(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["de-DE"], []),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["de-DE"], []),
            ]
        )
        router.devices["AAA"].inc("stt")
        original_timeout = wyoming_router.QUEUE_TIMEOUT
        wyoming_router.QUEUE_TIMEOUT = 5.0
        try:
            picked = router.pick_device("stt", language="de-DE")
            self.assertEqual(picked.serial, "BBB")
        finally:
            wyoming_router.QUEUE_TIMEOUT = original_timeout


class SessionHandlingTest(unittest.TestCase):
    def _run_session(self, router, client_bytes, backends):
        client = FakeSocket(client_bytes)
        router.connect = lambda host, port, timeout: backends[port]
        router.handle_client(client)
        return client

    def test_describe_returns_aggregated_info(self):
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], ["de-de-x-deb-local"])]
        )
        client = self._run_session(
            router, frame("describe", {}), {25300: FakeSocket(), 25200: FakeSocket()}
        )
        sent = client.sent.decode("utf-8")
        self.assertIn('"type": "info"', sent)
        self.assertIn("de-DE", sent)
        self.assertIn("de-de-x-deb-local", sent)

    def test_transcribe_forwards_first_frame_to_backend(self):
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])]
        )
        backend = FakeSocket()
        first = frame("transcribe", {"language": "de-DE"})
        client = self._run_session(
            router, first + frame("audio-chunk", None, b"\x00\x01"), {25300: backend}
        )
        # The backend must receive the transcribe frame plus the audio chunk.
        self.assertTrue(backend.sent.startswith(first))
        self.assertIn(b"\x00\x01", backend.sent)
        # Session completed: device released, sockets closed.
        self.assertEqual(router.devices["AAA"].stt_busy, 0)
        self.assertTrue(backend.closed)
        self.assertTrue(client.closed)

    def test_failover_when_backend_unreachable(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["de-DE"], []),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["de-DE"], []),
            ]
        )
        backend_b = FakeSocket()
        backends = {25300: OSError("refused"), 25301: backend_b}

        def fake_connect(host, port, timeout):
            b = backends[port]
            if isinstance(b, Exception):
                raise b
            return b

        first = frame("transcribe", {"language": "de-DE"})
        router.connect = fake_connect
        client = FakeSocket(first)
        router.handle_client(client)
        # Routed to the second device, no error frame sent to the client.
        self.assertTrue(backend_b.sent.startswith(first))
        self.assertNotIn(b'"type": "error"', client.sent)
        self.assertEqual(router.devices["BBB"].stt_busy, 0)

    def test_error_frame_when_no_device_available(self):
        router = make_router([])
        client = self._run_session(
            router, frame("transcribe", {"language": "de-DE"}), {}
        )
        sent = client.sent.decode("utf-8")
        self.assertIn('"type": "error"', sent)
        self.assertIn("no-device", sent)

    def test_busy_released_after_session(self):
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])]
        )
        backend = FakeSocket()
        self._run_session(
            router, frame("transcribe", {"language": "de-DE"}), {25300: backend}
        )
        self.assertEqual(router.devices["AAA"].stt_busy, 0)


class RegistryTest(unittest.TestCase):
    def test_load_registry_adds_and_removes(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = pathlib.Path(tmp) / "devices.json"
            router = wyoming_router.Router(
                registry_path=str(registry), state_path=str(pathlib.Path(tmp) / "s.json")
            )
            registry.write_text(
                '{"devices": [{"serial": "AAA", "model": "Pixel 6",'
                ' "stt_port": 25300, "tts_port": 25200}]}'
            )
            router.load_registry()
            self.assertIn("AAA", router.devices)
            registry.write_text('{"devices": []}')
            router.load_registry()
            self.assertNotIn("AAA", router.devices)

    def test_write_state_mirrors_busy_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = str(pathlib.Path(tmp) / "state.json")
            router = make_router(
                [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])],
                state_path=state_path,
            )
            router.devices["AAA"].inc("stt")
            router.write_state()
            import json

            state = json.loads(pathlib.Path(state_path).read_text())
            self.assertEqual(state["devices"]["AAA"]["stt_busy"], 1)
            self.assertEqual(state["devices"]["AAA"]["healthy_stt"], True)


if __name__ == "__main__":
    unittest.main()
