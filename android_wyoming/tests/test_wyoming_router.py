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
        self.timeout = "unset"
        self.shutdowns = []

    def sendall(self, data):
        self.sent.extend(data)

    def recv(self, n):
        if self.incoming:
            chunk = bytes(self.incoming[:n])
            del self.incoming[:n]
            return chunk
        return b""

    def settimeout(self, value):
        self.timeout = value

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


def fake_connect_factory(backends=None):
    """connect() double: maps port -> FakeSocket; Exception values raise."""
    backends = backends or {}

    def connect(host, port, timeout):
        b = backends.get(port)
        if b is None:
            b = FakeSocket()
        if isinstance(b, Exception):
            raise b
        return b

    return connect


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

    def test_aggregate_excludes_unhealthy_devices(self):
        # Regression: stale capabilities of a disconnected/crashed phone must
        # not keep being advertised.
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["de-DE"], ["de-de-x-deb-local"]),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["en-US"], ["en-us-x-tpf-local"]),
            ]
        )
        router.devices["BBB"].healthy_stt = False  # STT endpoint died
        router.devices["BBB"].healthy_tts = False  # TTS endpoint died
        info = router.aggregate_info()

        asr_langs = info["asr"][0]["models"][0]["languages"]
        self.assertEqual(asr_langs, ["de-DE"])  # only the healthy device
        voice_names = [v["name"] for v in info["tts"][0]["voices"]]
        self.assertEqual(voice_names, ["de-de-x-deb-local"])

        # Unhealthy devices are also not routed to.
        router.connect = fake_connect_factory()
        dev, _ = router.acquire_device("stt", language="en-US")
        self.assertEqual(dev.serial, "AAA")  # fallback to the healthy device


class DeviceAcquireTest(unittest.TestCase):
    def test_try_acquire_is_atomic(self):
        dev = wyoming_router.Device("AAA", "Pixel 6", 25300, 25200)
        self.assertTrue(dev.try_acquire("stt"))
        self.assertFalse(dev.try_acquire("stt"))  # already busy
        self.assertTrue(dev.try_acquire("tts"))  # other kind unaffected
        self.assertFalse(dev.try_acquire("tts"))
        dev.release("stt")
        self.assertTrue(dev.try_acquire("stt"))  # free again
        dev.release("stt")
        dev.release("tts")

    def test_concurrent_requests_never_share_a_device(self):
        # Regression: check-then-act race — four concurrent acquires against a
        # single device must never hold it simultaneously.
        router = make_router([("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])])
        router.connect = fake_connect_factory()
        dev = router.devices["AAA"]

        original_timeout = wyoming_router.QUEUE_TIMEOUT
        wyoming_router.QUEUE_TIMEOUT = 5.0
        holders = {"current": 0, "max": 0}
        lock = threading.Lock()
        acquired = []

        def worker():
            d, backend = router.acquire_device("stt", language="de-DE")
            acquired.append(d)
            if d is not None:
                with lock:
                    holders["current"] += 1
                    holders["max"] = max(holders["max"], holders["current"])
                time.sleep(0.05)
                with lock:
                    holders["current"] -= 1
                d.release("stt")

        try:
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            wyoming_router.QUEUE_TIMEOUT = original_timeout

        self.assertEqual(len(acquired), 4)  # every request eventually served
        self.assertEqual(holders["max"], 1)  # never two at once
        self.assertEqual(dev.stt_busy, 0)  # all released


class RoutingTest(unittest.TestCase):
    def setUp(self):
        self.router = None

    def test_transcribe_routes_to_language_matching_device(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["en-US"], []),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["de-DE"], []),
            ]
        )
        router.connect = fake_connect_factory()
        dev, backend = router.acquire_device("stt", language="de-DE")
        self.assertIsNotNone(dev)
        self.assertEqual(dev.serial, "BBB")
        self.assertIsInstance(backend, FakeSocket)

    def test_transcribe_prefix_match(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["de-AT"], []),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["en-US"], []),
            ]
        )
        router.connect = fake_connect_factory()
        dev, _ = router.acquire_device("stt", language="de-DE")
        self.assertEqual(dev.serial, "AAA")

    def test_synthesize_routes_to_voice_matching_device(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, [], ["en-us-x-tpf-local"]),
                ("BBB", "Pixel 8 Pro", 25301, 25201, [], ["de-de-x-deb-local"]),
            ]
        )
        router.connect = fake_connect_factory()
        dev, _ = router.acquire_device("tts", voice="de-de-x-deb-local")
        self.assertEqual(dev.serial, "BBB")

    def test_fallback_to_any_healthy_device(self):
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["en-US"], ["en-us-x-tpf-local"])]
        )
        router.connect = fake_connect_factory()
        # Unknown language/voice: still route somewhere instead of failing.
        dev, _ = router.acquire_device("stt", language="xx-XX")
        self.assertEqual(dev.serial, "AAA")
        dev.release("stt")
        dev, _ = router.acquire_device("tts", voice="unknown-voice")
        self.assertEqual(dev.serial, "AAA")

    def test_no_eligible_device(self):
        router = make_router([])
        router.connect = fake_connect_factory()
        dev, backend = router.acquire_device("stt", language="de-DE")
        self.assertIsNone(dev)
        self.assertIsNone(backend)


class BusyQueuingTest(unittest.TestCase):
    def test_queues_until_device_becomes_idle(self):
        router = make_router([("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])])
        router.connect = fake_connect_factory()
        dev = router.devices["AAA"]
        dev.try_acquire("stt")  # simulate an active session

        original_timeout = wyoming_router.QUEUE_TIMEOUT
        wyoming_router.QUEUE_TIMEOUT = 5.0
        try:
            def release():
                time.sleep(0.3)
                dev.release("stt")

            threading.Thread(target=release, daemon=True).start()
            picked, backend = router.acquire_device("stt", language="de-DE")
            self.assertEqual(picked.serial, "AAA")
            self.assertIsInstance(backend, FakeSocket)
        finally:
            wyoming_router.QUEUE_TIMEOUT = original_timeout

    def test_queue_timeout_returns_none(self):
        router = make_router([("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])])
        router.connect = fake_connect_factory()
        router.devices["AAA"].try_acquire("stt")
        original_timeout = wyoming_router.QUEUE_TIMEOUT
        wyoming_router.QUEUE_TIMEOUT = 0.4
        try:
            dev, backend = router.acquire_device("stt", language="de-DE")
            self.assertIsNone(dev)
            self.assertIsNone(backend)
        finally:
            wyoming_router.QUEUE_TIMEOUT = original_timeout

    def test_prefers_idle_over_busy_device(self):
        router = make_router(
            [
                ("AAA", "Pixel 6", 25300, 25200, ["de-DE"], []),
                ("BBB", "Pixel 8 Pro", 25301, 25201, ["de-DE"], []),
            ]
        )
        router.connect = fake_connect_factory()
        router.devices["AAA"].try_acquire("stt")
        picked, _ = router.acquire_device("stt", language="de-DE")
        self.assertEqual(picked.serial, "BBB")


class SessionHandlingTest(unittest.TestCase):
    def _run_session(self, router, client_bytes, backends):
        client = FakeSocket(client_bytes)
        router.connect = fake_connect_factory(backends)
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

    def test_session_socket_has_no_recv_timeout(self):
        # Regression: the 5 s connect timeout must not abort long sessions —
        # the backend socket timeout is cleared after connecting.
        router = make_router(
            [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])]
        )
        backend = FakeSocket()
        self._run_session(
            router, frame("transcribe", {"language": "de-DE"}), {25300: backend}
        )
        self.assertIsNone(backend.timeout)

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
        # The failed-over device was released, not left busy.
        self.assertEqual(router.devices["AAA"].stt_busy, 0)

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

    def test_maintenance_loop_detects_registry_change_quickly(self):
        # Regression: hot-plug must not wait for the capability TTL.
        with tempfile.TemporaryDirectory() as tmp:
            registry = pathlib.Path(tmp) / "devices.json"
            state = pathlib.Path(tmp) / "state.json"
            registry.write_text('{"devices": []}')
            router = wyoming_router.Router(
                registry_path=str(registry), state_path=str(state)
            )
            thread = threading.Thread(target=router.maintenance_loop, daemon=True)
            thread.start()
            time.sleep(0.3)
            registry.write_text(
                '{"devices": [{"serial": "AAA", "model": "Pixel 6",'
                ' "stt_port": 25300, "tts_port": 25200}]}'
            )
            # Well below CAPABILITY_TTL (15 s): the device must be registered.
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and "AAA" not in router.devices:
                time.sleep(0.05)
            self.assertIn("AAA", router.devices)
            router._stop.set()

    def test_write_state_mirrors_busy_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = str(pathlib.Path(tmp) / "state.json")
            router = make_router(
                [("AAA", "Pixel 6", 25300, 25200, ["de-DE"], [])],
                state_path=state_path,
            )
            router.devices["AAA"].try_acquire("stt")
            router.write_state()
            import json

            state = json.loads(pathlib.Path(state_path).read_text())
            self.assertEqual(state["devices"]["AAA"]["stt_busy"], 1)
            self.assertEqual(state["devices"]["AAA"]["healthy_stt"], True)


if __name__ == "__main__":
    unittest.main()
