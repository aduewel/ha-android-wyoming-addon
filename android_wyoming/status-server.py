#!/usr/bin/env python3
"""Status page for the Android Wyoming Voice Bridge add-on.

Serves a small HTML page (and JSON/benchmark endpoints) that mirrors the status
screen of the Android app: the detected phone, the on-device STT languages and
the installed offline TTS voices. Everything is collected live from the phone:

- device info via ``adb shell getprop``
- STT languages / TTS voices via a Wyoming ``describe`` against the local
  endpoint forwards (127.0.0.1:10300 / :10200)
- optional on-demand TTS/STT latency benchmark across all installed languages
  with pre-filled GitHub compatibility report

The page is cached for a few seconds so a browser polling it does not hammer
adb. Designed to run behind Home Assistant Ingress; it is fully self-contained
(inline CSS/JS, no relative asset links) so it works under the ingress proxy.
"""

import hashlib
import html
import json
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WYOMING_HOST = "127.0.0.1"
STT_PORT = 10300
TTS_PORT = 10200
CACHE_TTL = 8  # seconds
REPO_ISSUES_URL = "https://github.com/aduewel/ha-android-wyoming-addon/issues/new"

DEVICE_PROPS = {
    "model": "ro.product.model",
    "manufacturer": "ro.product.manufacturer",
    "android": "ro.build.version.release",
    "build": "ro.build.display.id",
}

BENCHMARK_PHRASES = {
    "de-DE": "Hallo, das ist ein Test der deutschen Sprachausgabe.",
    "en-US": "Hello, this is a test of the English speech output.",
    "en-GB": "Hello, this is a test of the English speech output.",
    "fr-FR": "Bonjour, ceci est un test de la synthèse vocale.",
    "es-ES": "Hola, esta es una prueba de la salida de voz.",
    "it-IT": "Ciao, questo è un test della sintesi vocale.",
    "nl-NL": "Hallo, dit is een test van de spraakuitvoer.",
    "pl-PL": "Cześć, to jest test syntezy mowy.",
    "pt-PT": "Olá, este é um teste da síntese de voz.",
    "pt-BR": "Olá, este é um teste da síntese de voz.",
    "ru-RU": "Привет, это тест синтеза речи.",
    "tr-TR": "Merhaba, bu konuşma sentezinin bir testidir.",
}


def _adb(*args):
    try:
        out = subprocess.run(
            ["adb", *args], capture_output=True, text=True, timeout=6
        )
        return out.stdout.strip()
    except Exception:
        return ""


def _wyoming_send(sock, etype, data=None, payload=b""):
    d = json.dumps(data or {}).encode("utf-8")
    meta = {"type": etype, "version": "1.0.0", "data_length": len(d)}
    if payload:
        meta["payload_length"] = len(payload)
    header = (json.dumps(meta) + "\n").encode("utf-8")
    sock.sendall(header + d + payload)


def _wyoming_read(f):
    line = f.readline()
    if not line:
        return None, {}, b""
    head = json.loads(line.decode("utf-8"))
    dlen = head.get("data_length", 0)
    plen = head.get("payload_length", 0)
    data = json.loads(f.read(dlen).decode("utf-8")) if dlen else {}
    payload = f.read(plen) if plen else b""
    return head.get("type"), data, payload


def _describe(port):
    """Send a Wyoming describe frame to WYOMING_HOST:port and return the info."""
    try:
        with socket.create_connection((WYOMING_HOST, port), timeout=5) as s:
            s.settimeout(5)
            f = s.makefile("rb")
            _wyoming_send(s, "describe", {})
            _, data, _ = _wyoming_read(f)
            return data or None
    except Exception:
        return None


def collect_hardware_details():
    """Gather SoC, RAM, app memory, and Google TTS package version via adb."""
    soc = _adb("shell", "getprop", "ro.board.platform") or _adb(
        "shell", "getprop", "ro.hardware"
    )
    meminfo = _adb("shell", "cat", "/proc/meminfo")
    ram_gb = None
    m = re.search(r"MemTotal:\s+(\d+)\s+kB", meminfo)
    if m:
        ram_gb = round(int(m.group(1)) / (1024 * 1024), 1)

    app_mem = _adb("shell", "dumpsys", "meminfo", "dev.local.wyomingbridge")
    app_ram_mb = None
    m2 = re.search(r"TOTAL PSS:\s+(\d+)", app_mem)
    if m2:
        app_ram_mb = round(int(m2.group(1)) / 1024, 1)

    tts_pkg = _adb("shell", "dumpsys", "package", "com.google.android.tts")
    tts_version = None
    m3 = re.search(r"versionName=([^\s]+)", tts_pkg)
    if m3:
        tts_version = m3.group(1)

    return {
        "soc": soc or "?",
        "ram_gb": ram_gb,
        "app_ram_mb": app_ram_mb,
        "tts_version": tts_version or "?",
    }


def _downsample_16k(pcm_bytes, src_rate):
    """Resample 16-bit mono PCM from src_rate to 16000 Hz using linear interp."""
    if not pcm_bytes or src_rate == 16000:
        return pcm_bytes
    n_in = len(pcm_bytes) // 2
    if n_in < 2:
        return pcm_bytes
    samples = struct.unpack(f"<{n_in}h", pcm_bytes[: n_in * 2])
    n_out = max(1, int(n_in * 16000 / src_rate))
    ratio = (n_in - 1) / max(1, n_out - 1)
    out = []
    for i in range(n_out):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[min(idx + 1, n_in - 1)]
        out.append(int(s0 + (s1 - s0) * frac))
    return struct.pack(f"<{len(out)}h", *out)


def _pick_voice_for_lang(tts_voices, lang):
    matches = [v for v in tts_voices if v.get("lang") == lang and v.get("id")]
    if not matches:
        prefix = lang.split("-")[0]
        matches = [
            v
            for v in tts_voices
            if v.get("lang", "").split("-")[0] == prefix and v.get("id")
        ]
    if not matches:
        return None
    matches.sort(key=lambda v: -v.get("quality", 0))
    return matches[0]["id"]


def _benchmark_one(lang, phrase, voice_id=None):
    res = {
        "language": lang,
        "voice": voice_id or "default",
        "tts_ok": False,
        "stt_ok": False,
        "tts_ttfb_ms": None,
        "tts_total_ms": None,
        "tts_rate": 24000,
        "tts_chunks": 0,
        "tts_dups": 0,
        "stt_ms": None,
        "stt_transcript": "",
    }
    pcm = bytearray()
    try:
        t0 = time.monotonic()
        with socket.create_connection((WYOMING_HOST, TTS_PORT), timeout=15) as s:
            s.settimeout(15)
            f = s.makefile("rb")
            synth_data = {"text": phrase}
            if voice_id:
                synth_data["voice"] = {"name": voice_id}
            _wyoming_send(s, "synthesize", synth_data)
            chunks = []
            while True:
                etype, data, payload = _wyoming_read(f)
                if etype is None:
                    raise RuntimeError("EOF before audio-stop")
                if etype == "audio-start":
                    res["tts_ttfb_ms"] = round((time.monotonic() - t0) * 1000)
                    res["tts_rate"] = data.get("rate", 24000)
                elif etype == "audio-chunk":
                    pcm.extend(payload)
                    chunks.append(payload)
                elif etype == "audio-stop":
                    res["tts_total_ms"] = round((time.monotonic() - t0) * 1000)
                    res["tts_chunks"] = len(chunks)
                    nz = [
                        hashlib.md5(c).hexdigest()
                        for c in chunks
                        if any(b != 0 for b in c)
                    ]
                    res["tts_dups"] = len(nz) - len(set(nz))
                    res["tts_ok"] = len(pcm) > 0
                    break
                elif etype == "error":
                    raise RuntimeError(data.get("text", "TTS error"))
    except Exception as e:
        res["tts_error"] = str(e)

    if res["tts_ok"]:
        try:
            pcm_16k = _downsample_16k(bytes(pcm), res["tts_rate"])
            # Pad 250 ms leading + 1000 ms trailing silence and stream at 1x
            # real-time (64 ms per 2048-byte chunk) so Soda's VAD locks cleanly.
            pcm_16k = (
                (b"\x00" * (16000 * 2 * 25 // 100))
                + pcm_16k
                + (b"\x00" * (16000 * 2))
            )
            with socket.create_connection((WYOMING_HOST, STT_PORT), timeout=20) as s:
                s.settimeout(20)
                f = s.makefile("rb")
                _wyoming_send(s, "transcribe", {"language": lang})
                _wyoming_send(
                    s, "audio-start", {"rate": 16000, "width": 2, "channels": 1}
                )
                time.sleep(0.2)
                for i in range(0, len(pcm_16k), 2048):
                    _wyoming_send(
                        s,
                        "audio-chunk",
                        {"rate": 16000, "width": 2, "channels": 1},
                        pcm_16k[i : i + 2048],
                    )
                    time.sleep(0.064)
                t_stop = time.monotonic()
                _wyoming_send(s, "audio-stop")
                etype, data, _ = _wyoming_read(f)
                res["stt_ms"] = round((time.monotonic() - t_stop) * 1000)
                if etype == "transcript":
                    res["stt_transcript"] = data.get("text", "")
                    res["stt_ok"] = bool(res["stt_transcript"])
                elif etype == "error":
                    raise RuntimeError(data.get("text", "STT error"))
                else:
                    raise RuntimeError(f"Unexpected event: {etype}")
        except Exception as e:
            res["stt_error"] = str(e)
    else:
        res["stt_error"] = "Skipped (TTS failed)"
    return res


def format_compatibility_report(status, hw, results):
    """Build a Markdown table row and pre-filled GitHub issue URL."""
    dev = status.get("device", {})
    model = " ".join(
        p for p in (dev.get("manufacturer", ""), dev.get("model", "")) if p
    ).strip() or "Unknown device"
    android = dev.get("android", "?")
    soc_ram = hw.get("soc", "?")
    if hw.get("ram_gb") is not None:
        soc_ram = f"{soc_ram} / {hw['ram_gb']} GB"

    stt_ok_list = [r for r in results if r.get("stt_ok")]
    tts_ok_list = [r for r in results if r.get("tts_ok")]

    if len(stt_ok_list) == len(results) and results:
        stt_times = ", ".join(f"{r['language']} {r['stt_ms']} ms" for r in results)
        stt_str = f"Working ({stt_times})"
    elif stt_ok_list:
        stt_times = ", ".join(
            f"{r['language']} {r['stt_ms']} ms" if r["stt_ok"] else f"{r['language']} failed"
            for r in results
        )
        stt_str = f"Partial ({stt_times})"
    else:
        err = results[0].get("stt_error", "error") if results else "no languages"
        stt_str = f"Failed ({err})"

    if len(tts_ok_list) == len(results) and results:
        avg_tts = round(sum(r["tts_total_ms"] for r in tts_ok_list) / len(tts_ok_list))
        total_dups = sum(r["tts_dups"] for r in tts_ok_list)
        rate = tts_ok_list[0]["tts_rate"]
        tts_str = f"Working ({rate} Hz, avg {avg_tts} ms, {total_dups} dups)"
    elif tts_ok_list:
        tts_str = f"Partial ({len(tts_ok_list)}/{len(results)} ok)"
    else:
        err = results[0].get("tts_error", "error") if results else "no languages"
        tts_str = f"Failed ({err})"

    avg_ttfb = (
        round(sum(r["tts_ttfb_ms"] for r in tts_ok_list) / len(tts_ok_list))
        if tts_ok_list
        else "?"
    )
    notes = (
        f"Google TTS {hw.get('tts_version', '?')}; "
        f"avg TTFB {avg_ttfb} ms; "
        f"App RAM {hw.get('app_ram_mb', '?')} MB"
    )
    md_row = f"| **{model}** | {android} | {soc_ram} | {stt_str} | {tts_str} | {notes} |"

    per_lang_rows = "\n".join(
        f"| `{r['language']}` | `{r['voice']}` | "
        f"{r['tts_ttfb_ms']} ms / {r['tts_total_ms']} ms ({r['tts_dups']} dups) | "
        f"{r['stt_ms']} ms | `{r['stt_transcript'] or r.get('stt_error', '')}` |"
        for r in results
    )

    title = f"Compatibility report: {model} (Android {android})"
    body = (
        "### Compatibility & Performance Report\n\n"
        "| Device | Android | SoC / RAM | STT (Soda) | TTS (Offline) | Notes |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        f"{md_row}\n\n"
        "<details>\n<summary>Per-language benchmark details</summary>\n\n"
        "| Language | Voice | TTS (TTFB / Total) | STT | Transcript / Error |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"{per_lang_rows}\n\n"
        f"- **Google TTS Package:** `{hw.get('tts_version')}`\n"
        f"- **Bridge App PSS:** `{hw.get('app_ram_mb')} MB`\n"
        "</details>\n"
    )
    issue_url = (
        f"{REPO_ISSUES_URL}?title={urllib.parse.quote(title)}"
        f"&body={urllib.parse.quote(body)}"
    )
    return {"markdown_row": md_row, "github_issue_url": issue_url}


def run_benchmark():
    """Run live TTS + STT loopback benchmark across all installed STT languages."""
    status = collect()
    hw = collect_hardware_details()
    langs = status.get("stt_languages") or ["en-US"]
    tts_voices = status.get("tts_voices") or []

    results = []
    for lang in langs:
        phrase = BENCHMARK_PHRASES.get(
            lang, "Hello, this is a test of the speech output."
        )
        voice_id = _pick_voice_for_lang(tts_voices, lang)
        res = _benchmark_one(lang, phrase, voice_id)
        stt_err = res.get("stt_error", "")
        if "not installed" in stt_err or "error 12" in stt_err or "error 13" in stt_err:
            continue
        results.append(res)

    report = format_compatibility_report(status, hw, results)
    return {
        "device": status.get("device", {}),
        "hardware": hw,
        "results": results,
        **report,
    }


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
                        "id": voice.get("name", ""),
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
    svc = [
        f'STT :{STT_PORT} <b>{"up" if status["stt_up"] else "down"}</b>',
        f'TTS :{TTS_PORT} <b>{"up" if status["tts_up"] else "down"}</b>',
    ]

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
  .btn {{ background:#1a73e8; color:#fff; border:none; border-radius:8px;
          padding:8px 14px; font-size:13px; cursor:pointer; text-decoration:none;
          display:inline-block; margin-right:8px; }}
  .btn.sec {{ background:#2d333b; color:#e8eaed; }}
  .btn:disabled {{ opacity:.5; cursor:wait; }}
  pre {{ background:#111418; padding:10px; border-radius:8px; overflow-x:auto;
         font-size:12px; color:#cfd3d8; }}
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
    <h2>Compatibility &amp; Performance Benchmark</h2>
    <button id="bench-btn" class="btn" onclick="runBenchmark()">Run Benchmark</button>
    <span id="bench-status" class="muted"></span>
    <div id="bench-out" style="display:none; margin-top:12px;">
      <div id="bench-summary" style="font-size:13px; line-height:1.6;"></div>
      <pre id="bench-md"></pre>
      <button class="btn sec" onclick="copyMd()">Copy Markdown</button>
      <a id="gh-link" class="btn" target="_blank" rel="noopener">Submit to GitHub</a>
    </div>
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
    auto-refreshes every 5 s (paused during benchmark)</div>
  <script>
    let reloadTimer = setTimeout(() => location.reload(), 5000);
    async function runBenchmark() {{
      clearTimeout(reloadTimer);
      const btn = document.getElementById('bench-btn');
      const st = document.getElementById('bench-status');
      const out = document.getElementById('bench-out');
      btn.disabled = true;
      st.textContent = 'Running TTS + STT benchmark for all installed languages...';
      try {{
        const resp = await fetch('benchmark', {{ method: 'POST' }});
        const data = await resp.json();
        const hw = data.hardware;
        const lines = data.results.map(r =>
          '<div><b>' + r.language + '</b> (' + r.voice + '): ' +
          'TTS ' + (r.tts_ok ? r.tts_total_ms + ' ms (TTFB ' + r.tts_ttfb_ms + ' ms, ' + r.tts_dups + ' dups)' : 'Failed: ' + r.tts_error) +
          ' · STT ' + (r.stt_ok ? r.stt_ms + ' ms ("' + r.stt_transcript + '")' : 'Failed: ' + r.stt_error) + '</div>'
        ).join('');
        document.getElementById('bench-summary').innerHTML =
          '<div><b>SoC / RAM:</b> ' + hw.soc + (hw.ram_gb ? ' / ' + hw.ram_gb + ' GB' : '') + ' · <b>App RAM:</b> ' + (hw.app_ram_mb || '?') + ' MB</div>' + lines;
        document.getElementById('bench-md').textContent = data.markdown_row;
        document.getElementById('gh-link').href = data.github_issue_url;
        out.style.display = 'block';
        st.textContent = 'Done.';
      }} catch (e) {{
        st.textContent = 'Error: ' + e;
      }} finally {{
        btn.disabled = false;
      }}
    }}
    function copyMd() {{
      navigator.clipboard.writeText(document.getElementById('bench-md').textContent);
      document.getElementById('bench-status').textContent = 'Copied!';
    }}
  </script>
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
        if self.path.startswith("/status.json"):
            self._send(json.dumps(get_status()), "application/json")
        elif self.path.startswith("/benchmark"):
            self._send(json.dumps(run_benchmark()), "application/json")
        else:
            self._send(render_html(get_status()), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path.startswith("/benchmark"):
            self._send(json.dumps(run_benchmark()), "application/json")
        else:
            self.send_error(404)

    def log_message(self, fmt, *args):  # keep the add-on log clean
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
