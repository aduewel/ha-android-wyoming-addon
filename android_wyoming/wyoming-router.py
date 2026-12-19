#!/usr/bin/env python3
"""Wyoming load-balancing router for multiple USB-connected Android phones.

Home Assistant keeps seeing a single STT (:10300) and TTS (:10200) endpoint.
This router replaces the former socat proxies and forwards every session to an
idle, capability-matched phone:

- The ADB watchdog (``run.sh``) enumerates connected phones, assigns per-device
  internal forward ports (STT ``25300 + idx``, TTS ``25200 + idx``) and writes
  a live device registry to ``/tmp/wyoming_devices.json``.
- This router reads that registry, probes each phone's Wyoming ``describe`` to
  learn its STT languages / TTS voices, and routes ``transcribe`` /
  ``synthesize`` requests to the best idle device.
- ``describe`` requests are answered with the deduplicated union of all healthy
  devices' capabilities, so Home Assistant sees one aggregated STT/TTS entity.
- If every matching device is busy, sessions queue briefly (up to
  ``QUEUE_TIMEOUT``); if a backend disconnects before streaming starts, the
  router fails over to the next eligible device.
- Per-device busy/health state is mirrored to ``/tmp/wyoming_router_state.json``
  for the Ingress status page.

The Android app needs no changes: every phone keeps listening on its own
127.0.0.1:10300 / :10200, exposed via per-device adb forwards.
"""

import json
import os
import socket
import sys
import threading
import time

REGISTRY_PATH = "/tmp/wyoming_devices.json"
STATE_PATH = "/tmp/wyoming_router_state.json"
STT_PORT = 10300
TTS_PORT = 10200
PROTOCOL_VERSION = "1.0.0"

# How long a session waits for a busy-but-matching device to become idle.
QUEUE_TIMEOUT = 60.0
# Poll interval while waiting for an idle device.
POLL_INTERVAL = 0.2
# Re-probe device describe at most this often (seconds).
CAPABILITY_TTL = 15.0
# Backend connect timeout.
CONNECT_TIMEOUT = 5.0

PROGRAM_NAME = "Android Wyoming Voice Bridge"
ATTRIBUTION = {
    "name": "André Düwel",
    "url": "https://github.com/aduewel/ha-android-wyoming-addon",
}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] [wyoming-router] {msg}", flush=True)


# ------------------------------------------------------------------------------
# Wyoming frame I/O
# ------------------------------------------------------------------------------
class FrameReader:
    """Buffered frame reader over a socket-like object (``recv``)."""

    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()

    def _fill(self):
        try:
            chunk = self.sock.recv(65536)
        except OSError:
            return False
        if not chunk:
            return False
        self.buf.extend(chunk)
        return True

    def read_frame(self):
        """Read one Wyoming frame. Returns (type, data, payload, raw) or None."""
        while b"\n" not in self.buf:
            if not self._fill():
                return None
        idx = self.buf.index(b"\n")
        header_raw = bytes(self.buf[: idx + 1])
        try:
            header = json.loads(header_raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        dlen = header.get("data_length", 0)
        plen = header.get("payload_length", 0)
        while len(self.buf) - idx - 1 < dlen + plen:
            if not self._fill():
                return None
        data_raw = bytes(self.buf[idx + 1 : idx + 1 + dlen])
        payload = bytes(self.buf[idx + 1 + dlen : idx + 1 + dlen + plen])
        del self.buf[: idx + 1 + dlen + plen]
        try:
            data = json.loads(data_raw.decode("utf-8")) if data_raw else {}
        except (ValueError, UnicodeDecodeError):
            data = {}
        return header.get("type"), data, payload, header_raw + data_raw + payload

    def recv(self, n):
        """Raw byte pump: return up to n bytes (b"" on EOF)."""
        while not self.buf:
            if not self._fill():
                return b""
        chunk = bytes(self.buf[:n])
        del self.buf[:n]
        return chunk


def send_frame(sock, etype, data=None, payload=b""):
    d = json.dumps(data or {}).encode("utf-8")
    meta = {"type": etype, "version": PROTOCOL_VERSION, "data_length": len(d)}
    if payload:
        meta["payload_length"] = len(payload)
    header = (json.dumps(meta) + "\n").encode("utf-8")
    sock.sendall(header + d + payload)


# ------------------------------------------------------------------------------
# Device model
# ------------------------------------------------------------------------------
class Device:
    """One USB-connected Android phone with its adb forward ports."""

    def __init__(self, serial, model, stt_port, tts_port):
        self.serial = serial
        self.model = model
        self.stt_port = stt_port
        self.tts_port = tts_port
        self.lock = threading.Lock()
        self.stt_busy = 0
        self.tts_busy = 0
        self.healthy_stt = False
        self.healthy_tts = False
        self.stt_languages = []
        self.tts_voices = []  # [{"name": ..., "languages": [...]}]
        self.checked_at = 0.0

    def busy(self, kind):
        with self.lock:
            return (self.stt_busy if kind == "stt" else self.tts_busy) > 0

    def try_acquire(self, kind):
        """Atomically claim the device for one session.

        Returns True when the device was idle and is now marked busy, False
        when it already serves a session of that kind. The check-and-increment
        happens under ``dev.lock`` in a single step, so two concurrent requests
        can never acquire the same device simultaneously.
        """
        with self.lock:
            if kind == "stt":
                if self.stt_busy > 0:
                    return False
                self.stt_busy += 1
                return True
            if self.tts_busy > 0:
                return False
            self.tts_busy += 1
            return True

    def release(self, kind):
        with self.lock:
            if kind == "stt":
                self.stt_busy = max(0, self.stt_busy - 1)
            else:
                self.tts_busy = max(0, self.tts_busy - 1)


def _extract_languages(info):
    langs = set()
    for asr in (info or {}).get("asr", []) or []:
        for model in asr.get("models", []) or []:
            langs.update(model.get("languages", []) or [])
    return sorted(langs)


def _extract_voices(info):
    voices = []
    for tts in (info or {}).get("tts", []) or []:
        for voice in tts.get("voices", []) or []:
            if not voice.get("installed", True):
                continue
            entry = {
                "name": voice.get("name", ""),
                "languages": voice.get("languages") or [],
                "installed": True,
            }
            if voice.get("description"):
                entry["description"] = voice["description"]
            voices.append(entry)
    return voices


# ------------------------------------------------------------------------------
# Router
# ------------------------------------------------------------------------------
class Router:
    def __init__(self, registry_path=REGISTRY_PATH, state_path=STATE_PATH, connect=None):
        self.registry_path = registry_path
        self.state_path = state_path
        self.connect = connect or _default_connect
        self.devices = {}  # serial -> Device
        self.devices_lock = threading.Lock()
        self._stop = threading.Event()

    # -- registry -------------------------------------------------------------
    def load_registry(self):
        """Sync the in-memory device set with the registry file."""
        try:
            with open(self.registry_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {"devices": []}
        wanted = {}
        for d in data.get("devices", []) or []:
            serial = d.get("serial")
            if not serial:
                continue
            wanted[serial] = d
        with self.devices_lock:
            for serial, d in wanted.items():
                dev = self.devices.get(serial)
                if dev is None:
                    dev = Device(
                        serial,
                        d.get("model", ""),
                        int(d.get("stt_port", 0)),
                        int(d.get("tts_port", 0)),
                    )
                    self.devices[serial] = dev
                    log(f"Registered device {serial} ({d.get('model', '?')})")
                else:
                    dev.model = d.get("model", dev.model)
                    dev.stt_port = int(d.get("stt_port", dev.stt_port))
                    dev.tts_port = int(d.get("tts_port", dev.tts_port))
            for serial in list(self.devices):
                if serial not in wanted:
                    log(f"Unregistered device {serial}")
                    del self.devices[serial]

    # -- capability probing ----------------------------------------------------
    def _describe(self, host, port):
        with self.connect(host, port, CONNECT_TIMEOUT) as s:
            send_frame(s, "describe", {})
            reader = FrameReader(s)
            frame = reader.read_frame()
            if frame is None:
                return None
            etype, data, _, _ = frame
            return data if etype == "info" else None

    def refresh_device(self, dev):
        """Probe one device's endpoints; never raises."""
        for kind, port in (("stt", dev.stt_port), ("tts", dev.tts_port)):
            if not port:
                continue
            try:
                info = self._describe("127.0.0.1", port)
            except OSError:
                info = None
            with dev.lock:
                if kind == "stt":
                    dev.healthy_stt = info is not None
                    if info is not None:
                        dev.stt_languages = _extract_languages(info)
                else:
                    dev.healthy_tts = info is not None
                    if info is not None:
                        dev.tts_voices = _extract_voices(info)
        dev.checked_at = time.monotonic()

    def refresh_all(self):
        with self.devices_lock:
            devices = list(self.devices.values())
        for dev in devices:
            self.refresh_device(dev)
        self.write_state()

    def _ensure_fresh(self, dev, kind):
        """Make sure the device's capabilities are known (probe if stale)."""
        if time.monotonic() - dev.checked_at < CAPABILITY_TTL:
            return
        self.refresh_device(dev)

    # -- aggregated describe ---------------------------------------------------
    def aggregate_info(self):
        """Build the deduplicated union of all healthy devices' capabilities."""
        with self.devices_lock:
            devices = list(self.devices.values())
        languages = set()
        voices = {}
        for dev in devices:
            # Only advertise capabilities of devices that are currently
            # healthy; stale entries of a disconnected/crashed phone would
            # otherwise keep routing sessions into a dead endpoint.
            if dev.healthy_stt:
                languages.update(dev.stt_languages)
            if dev.healthy_tts:
                for v in dev.tts_voices:
                    if v["name"]:
                        voices.setdefault(v["name"], v)
        info = {}
        if languages:
            info["asr"] = [
                {
                    "name": f"{PROGRAM_NAME} STT",
                    "attribution": ATTRIBUTION,
                    "installed": True,
                    "models": [
                        {
                            "name": "On-device speech recognition",
                            "languages": sorted(languages),
                            "attribution": ATTRIBUTION,
                            "installed": True,
                        }
                    ],
                    "requires_external_vad": False,
                    "prefers_auto_gain_enabled": False,
                    "prefers_noise_reduction_enabled": False,
                    "supports_transcript_streaming": False,
                }
            ]
        if voices:
            info["tts"] = [
                {
                    "name": f"{PROGRAM_NAME} TTS",
                    "attribution": ATTRIBUTION,
                    "installed": True,
                    "voices": [
                        {**v, "installed": True, "attribution": ATTRIBUTION}
                        for v in sorted(voices.values(), key=lambda v: v["name"])
                    ],
                    "supports_synthesize_streaming": False,
                }
            ]
        return info

    # -- routing ----------------------------------------------------------------
    @staticmethod
    def _match_score(dev, kind, language, voice):
        """2 = exact capability match, 1 = language-prefix match, 0 = fallback."""
        if kind == "stt":
            if not language:
                return 0
            langs = dev.stt_languages
            if language in langs:
                return 2
            prefix = language.split("-")[0]
            if any(l.split("-")[0] == prefix for l in langs):
                return 1
            return 0
        if voice:
            names = {v["name"] for v in dev.tts_voices}
            if voice in names:
                return 2
            return 0
        return 0

    def eligible(self, kind, language=None, voice=None):
        """Healthy devices for a session, best capability match first."""
        result = []
        with self.devices_lock:
            devices = list(self.devices.values())
        for dev in devices:
            healthy = dev.healthy_stt if kind == "stt" else dev.healthy_tts
            if not healthy:
                continue
            result.append((self._match_score(dev, kind, language, voice), dev))
        result.sort(key=lambda pair: -pair[0])
        return [dev for _, dev in result]

    def _wait_acquire(self, dev, kind, timeout):
        """Poll ``try_acquire`` until it succeeds or the timeout expires."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if dev.try_acquire(kind):
                return True
            self._stop.wait(POLL_INTERVAL)
        return dev.try_acquire(kind)

    def acquire_device(self, kind, language=None, voice=None):
        """Pick an idle, capability-matched device and connect to it.

        Single selection path shared by the live session handler and the
        tests. Returns ``(device, backend)`` or ``(None, None)`` when no
        device is available. The device is acquired atomically
        (``try_acquire``) and stays acquired for the caller's session; it is
        released on connect failures before failing over.

        - best capability match first;
        - idle devices are tried first;
        - if every matching device is busy, sessions queue briefly on the
          best match (up to ``QUEUE_TIMEOUT``);
        - an unreachable backend triggers failover to the next candidate.
        """
        candidates = self.eligible(kind, language, voice)
        if not candidates:
            return None, None

        # Phase 1: try every idle candidate (best match first).
        for candidate in [d for d in candidates if not d.busy(kind)]:
            if not candidate.try_acquire(kind):
                continue  # lost the race against a concurrent request
            backend = self.connect_backend(candidate, kind)
            if backend is None:
                candidate.release(kind)
                log(f"Device {candidate.serial} unreachable - failing over")
                continue
            return candidate, backend

        # Phase 2: all matching devices busy (or lost races): queue briefly.
        for candidate in candidates:
            if not self._wait_acquire(candidate, kind, QUEUE_TIMEOUT):
                continue
            backend = self.connect_backend(candidate, kind)
            if backend is None:
                candidate.release(kind)
                log(f"Device {candidate.serial} unreachable - failing over")
                continue
            return candidate, backend

        return None, None

    def connect_backend(self, dev, kind):
        port = dev.stt_port if kind == "stt" else dev.tts_port
        try:
            backend = self.connect("127.0.0.1", port, CONNECT_TIMEOUT)
        except OSError:
            return None
        # CONNECT_TIMEOUT applies to the TCP connect only: clear it so long
        # STT/TTS sessions (which can stream for many seconds without
        # partials) are not aborted by a per-recv timeout mid-stream.
        try:
            backend.settimeout(None)
        except (OSError, AttributeError):
            pass
        return backend

    # -- session handling --------------------------------------------------------
    def handle_client(self, client):
        try:
            self._handle_client(client)
        except Exception as e:  # noqa: BLE001 - keep the router alive
            log(f"Session error: {e}")
        finally:
            try:
                client.close()
            except OSError:
                pass

    def _handle_client(self, client):
        reader = FrameReader(client)
        frame = reader.read_frame()
        if frame is None:
            return
        etype, data, _, raw = frame

        if etype == "describe":
            send_frame(client, "info", self.aggregate_info())
            return

        if etype == "transcribe":
            kind, language, voice = "stt", data.get("language"), None
        elif etype == "synthesize":
            kind = "tts"
            voice = (data.get("voice") or {}).get("name")
            language = None
        else:
            send_frame(client, "error", {"code": "invalid-request", "text": f"Unknown event {etype}"})
            return

        # Make capabilities fresh for all candidates (cheap when cached).
        for dev in self.eligible(kind, language, voice):
            self._ensure_fresh(dev, kind)

        # Single selection path: idle-preferred, atomic acquire, brief
        # queuing when all matching devices are busy, failover on connect
        # errors. The returned device stays acquired for this session.
        dev, backend = self.acquire_device(kind, language, voice)
        if dev is None or backend is None:
            send_frame(
                client,
                "error",
                {"code": "no-device", "text": "No Android device available"},
            )
            return

        self.write_state()
        log(f"Routing {kind} session ({language or voice or 'default'}) to {dev.serial}")
        try:
            backend.sendall(raw)
            # Pump both directions concurrently: the client→backend direction
            # blocks until the client closes or sends more, so the
            # backend→client relay must run on its own thread.
            upstream = threading.Thread(
                target=self._pump, args=(reader, backend), daemon=True
            )
            upstream.start()
            self._pump_backend(backend, client)
            upstream.join(timeout=30)
        finally:
            dev.release(kind)
            self.write_state()
            for sock in (backend, client):
                try:
                    sock.close()
                except OSError:
                    pass
            log(f"Session on {dev.serial} finished")

    @staticmethod
    def _pump(reader, dest):
        while True:
            chunk = reader.recv(65536)
            if not chunk:
                break
            try:
                dest.sendall(chunk)
            except OSError:
                break
        try:
            dest.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    @staticmethod
    def _pump_backend(backend, client):
        while True:
            try:
                chunk = backend.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            try:
                client.sendall(chunk)
            except OSError:
                break
        try:
            client.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    # -- state mirror for the status page ---------------------------------------
    def write_state(self):
        with self.devices_lock:
            devices = list(self.devices.values())
        state = {}
        for dev in devices:
            with dev.lock:
                state[dev.serial] = {
                    "model": dev.model,
                    "stt_busy": dev.stt_busy,
                    "tts_busy": dev.tts_busy,
                    "healthy_stt": dev.healthy_stt,
                    "healthy_tts": dev.healthy_tts,
                }
        tmp = self.state_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"devices": state}, f)
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    # -- background threads -------------------------------------------------------
    def maintenance_loop(self):
        # Poll the registry file's mtime every second so a hot-plugged phone
        # is picked up immediately, while capability re-probing stays at
        # CAPABILITY_TTL (describe probes are comparatively expensive).
        last_mtime = None
        last_refresh = 0.0
        while not self._stop.is_set():
            try:
                mtime = os.path.getmtime(self.registry_path)
            except OSError:
                mtime = None
            if mtime != last_mtime:
                last_mtime = mtime
                self.load_registry()
            now = time.monotonic()
            if now - last_refresh >= CAPABILITY_TTL:
                last_refresh = now
                self.refresh_all()
            self._stop.wait(1.0)

    def serve(self, stt_port=STT_PORT, tts_port=TTS_PORT):
        servers = []
        for port in (stt_port, tts_port):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", port))
            s.listen(16)
            servers.append(s)
            log(f"Listening on 0.0.0.0:{port}")

        threading.Thread(target=self.maintenance_loop, daemon=True).start()

        def acceptor(server):
            while not self._stop.is_set():
                try:
                    client, _ = server.accept()
                except OSError:
                    break
                threading.Thread(
                    target=self.handle_client, args=(client,), daemon=True
                ).start()

        for server in servers:
            threading.Thread(target=acceptor, args=(server,), daemon=True).start()

        while True:
            self._stop.wait(3600)


def _default_connect(host, port, timeout):
    s = socket.create_connection((host, port), timeout=timeout)
    s.settimeout(timeout)
    return s


def main():
    stt_port = int(sys.argv[1]) if len(sys.argv) > 1 else STT_PORT
    tts_port = int(sys.argv[2]) if len(sys.argv) > 2 else TTS_PORT
    Router().serve(stt_port, tts_port)


if __name__ == "__main__":
    main()
