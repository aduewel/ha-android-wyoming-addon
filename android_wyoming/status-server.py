#!/usr/bin/env python3
"""Status page for the Android Wyoming Voice Bridge add-on.

Serves a small HTML page (and a JSON endpoint) that mirrors the status screen
of the Android app: the detected phone, the on-device STT languages and the
installed offline TTS voices. Everything is collected live from the phone:

- device info via ``adb shell getprop``
- STT languages / TTS voices via a Wyoming ``describe`` against the local
  endpoint forwards (127.0.0.1:10300 / :10200)

The page is cached for a few seconds so a browser polling it does not hammer
adb. Designed to run behind Home Assistant Ingress; it is fully self-contained
(inline CSS/JS, no relative asset links) so it works under the ingress proxy.
"""

import html
import json
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STT_PORT = 10300
TTS_PORT = 10200
CACHE_TTL = 8  # seconds

DEVICE_PROPS = {
    "model": "ro.product.model",
    "manufacturer": "ro.product.manufacturer",
    "android": "ro.build.version.release",
    "build": "ro.build.display.id",
}


def _adb(*args):
    try:
        out = subprocess.run(
            ["adb", *args], capture_output=True, text=True, timeout=6
        )
        return out.stdout.strip()
    except Exception:
        return ""


def _describe(port):
    """Send a Wyoming describe frame to localhost:port and return the info."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.settimeout(5)
            data = b"{}"
            header = json.dumps(
                {
                    "type": "describe",
                    "version": "1.0.0",
                    "data_length": len(data),
                    "payload_length": 0,
                }
            ) + "\n"
            s.sendall(header.encode() + data)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(1)
                if not chunk:
                    return None
                buf += chunk
            head = json.loads(buf)
            payload = b""
            while len(payload) < head.get("data_length", 0):
                chunk = s.recv(head["data_length"] - len(payload))
                if not chunk:
                    break
                payload += chunk
            return json.loads(payload) if payload else None
    except Exception:
        return None


def collect():
    """Gather device + language/voice status. Never raises."""
    status = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "device_connected": False,
        "device": {},
        "stt_up": False,
        "tts_up": False,
        "stt_languages": [],
        "tts_voices": [],
    }

    serial = _adb("get-state")
    if serial == "device":
        status["device_connected"] = True
        for key, prop in DEVICE_PROPS.items():
            status["device"][key] = _adb("shell", "getprop", prop)
        status["device"]["serial"] = _adb("get-serialno")

    stt_info = _describe(STT_PORT)
    if stt_info:
        status["stt_up"] = True
        for asr in stt_info.get("asr", []) or []:
            for model in asr.get("models", []) or []:
                status["stt_languages"].extend(model.get("languages", []) or [])

    tts_info = _describe(TTS_PORT)
    if tts_info:
        status["tts_up"] = True
        for tts in tts_info.get("tts", []) or []:
            for voice in tts.get("voices", []) or []:
                if not voice.get("installed", True):
                    continue
                langs = voice.get("languages") or []
                lang = langs[0] if langs else (voice.get("lang") or "?")
                status["tts_voices"].append(
                    {
                        # Prefer the human-readable description over the
                        # internal voice name.
                        "name": voice.get("description") or voice.get("name", "?"),
                        "lang": lang,
                        "quality": voice.get("quality", 0),
                    }
                )

    status["stt_languages"] = sorted(set(status["stt_languages"]))
    return status


_cache = {"ts": 0.0, "data": None}


def get_status():
    now = time.time()
    if _cache["data"] is None or now - _cache["ts"] > CACHE_TTL:
        _cache["data"] = collect()
        _cache["ts"] = now
    return _cache["data"]


def _chip(text, color):
    return (
        f'<span class="chip" style="background:{color}">{html.escape(str(text))}</span>'
    )


def render_html(status):
    dev = status.get("device", {})
    connected = status.get("device_connected")
    if connected:
        device_line = " · ".join(
            html.escape(str(dev.get(k, "?")))
            for k in ("manufacturer", "model")
            if dev.get(k)
        ) or "Android device"
        extra = f' (Android {html.escape(str(dev.get("android", "?")))})'
    else:
        device_line = "No device connected"
        extra = ""

    dot = "#2E7D32" if (status["stt_up"] or status["tts_up"]) else "#9E9E9E"
    svc = []
    svc.append(
        f'STT :{STT_PORT} <b>{"up" if status["stt_up"] else "down"}</b>'
    )
    svc.append(
        f'TTS :{TTS_PORT} <b>{"up" if status["tts_up"] else "down"}</b>'
    )

    stt_chips = "".join(_chip(lang, "#1b5e20") for lang in status["stt_languages"])
    if not stt_chips:
        stt_chips = '<span class="muted">none installed</span>'

    # Group TTS voices per language.
    by_lang = {}
    for v in status["tts_voices"]:
        by_lang.setdefault(v["lang"], []).append(v)
    tts_blocks = []
    for lang in sorted(by_lang):
        voices = sorted(by_lang[lang], key=lambda v: -v.get("quality", 0))
        names = ", ".join(html.escape(v["name"]) for v in voices)
        tts_blocks.append(
            f'<div class="lang">{_chip(f"{lang} · {len(voices)}", "#0d47a1")}'
            f'<div class="names">{names}</div></div>'
        )
    tts_html = "".join(tts_blocks) or '<span class="muted">none installed</span>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Android Wyoming Voice Bridge</title>
<style>
  body {{ font-family: system-ui, sans-serif; background:#111418; color:#e8eaed;
         margin:0; padding:24px; }}
  h1 {{ font-size:20px; display:flex; align-items:center; gap:10px; margin:0 0 4px; }}
  .dot {{ width:12px; height:12px; border-radius:50%; background:{dot};
          display:inline-block; }}
  .muted {{ color:#9aa0a6; }}
  .card {{ background:#1b1f24; border-radius:12px; padding:16px 18px; margin:14px 0; }}
  .card h2 {{ font-size:14px; text-transform:uppercase; letter-spacing:.06em;
              color:#9aa0a6; margin:0 0 10px; }}
  .chip {{ display:inline-block; padding:3px 10px; border-radius:999px;
           font-size:13px; margin:0 6px 6px 0; color:#fff; }}
  .lang {{ margin:8px 0; }}
  .names {{ color:#cfd3d8; font-size:13px; margin:4px 0 0 4px; }}
  .svc b {{ color:#8ab4f8; }}
  .foot {{ color:#9aa0a6; font-size:12px; margin-top:18px; }}
</style>
</head>
<body>
  <h1><span class="dot"></span> Android Wyoming Voice Bridge</h1>
  <div class="card">
    <h2>Device</h2>
    <div>{device_line}{extra}</div>
    <div class="svc muted" style="margin-top:8px">{' &nbsp; '.join(svc)}</div>
  </div>
  <div class="card">
    <h2>Speech-to-text languages (on device)</h2>
    <div>{stt_chips}</div>
  </div>
  <div class="card">
    <h2>Text-to-speech voices (offline)</h2>
    {tts_html}
  </div>
  <div class="foot">Updated {html.escape(status.get("updated", ""))} ·
    auto-refreshes every 5 s</div>
  <script>setTimeout(() => location.reload(), 5000);</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype):
        raw = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        status = get_status()
        if self.path.startswith("/status.json"):
            self._send(json.dumps(status), "application/json")
        else:
            self._send(render_html(status), "text/html; charset=utf-8")

    def log_message(self, fmt, *args):  # keep the add-on log clean
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()