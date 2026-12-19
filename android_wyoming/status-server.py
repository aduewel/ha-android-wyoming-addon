#!/usr/bin/env python3
"""Status page for the Android Wyoming Voice Bridge add-on (multi-device).

Serves a small HTML page (and JSON/benchmark endpoints) that mirrors the status
screen of the Android app for **every** USB-connected phone: per-device model,
Android version, serial, busy/idle state and the on-device STT languages and
offline TTS voices. Everything is collected live:

- device list from the Wyoming router's registry file
  (``/tmp/wyoming_devices.json``, written by ``run.sh``)
- busy/health state from the router's state mirror
  (``/tmp/wyoming_router_state.json``)
- device info via ``adb -s <serial> shell getprop``
- STT languages / TTS voices via a Wyoming ``describe`` against each device's
  internal forward ports
- optional on-demand TTS/STT latency benchmark per device (or across all
  connected devices) with a pre-filled GitHub compatibility report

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

import usb_hint

WYOMING_HOST = "127.0.0.1"
STT_PORT = 10300
TTS_PORT = 10200
SUPERTONIC_STATUS_FILE = "/tmp/supertonic_status.json"
PACKAGE = "dev.local.wyomingbridge"
REGISTRY_PATH = "/tmp/wyoming_devices.json"
ROUTER_STATE_PATH = "/tmp/wyoming_router_state.json"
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


def _adb(serial, *args):
    try:
        out = subprocess.run(
            ["adb", "-s", serial, *args], capture_output=True, text=True, timeout=6
        )
        return out.stdout.strip()
    except Exception:
        return ""


def _read_registry():
    """Device list maintained by run.sh (serial, model, forward ports)."""
    try:
        with open(REGISTRY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("devices", []) or []
    except Exception:
        return []


def _read_router_state():
    """Per-device busy/health mirror written by wyoming-router.py."""
    try:
        with open(ROUTER_STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("devices", {}) or {}
    except Exception:
        return {}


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


def _parse_stt_languages(info):
    langs = set()
    for asr in (info or {}).get("asr", []) or []:
        for model in asr.get("models", []) or []:
            langs.update(model.get("languages", []) or [])
    return sorted(langs)


def _parse_tts_voices(info):
    voices = []
    for tts in (info or {}).get("tts", []) or []:
        for voice in tts.get("voices", []) or []:
            if not voice.get("installed", True):
                continue
            langs = voice.get("languages") or []
            lang = langs[0] if langs else (voice.get("lang") or "?")
            voices.append(
                {
                    "id": voice.get("name", ""),
                    # Prefer the human-readable description over the
                    # internal voice name.
                    "name": voice.get("description") or voice.get("name", "?"),
                    "lang": lang,
                    "quality": voice.get("quality", 0),
                }
            )
    return voices


def _device_props(serial):
    """Read model/manufacturer/android/build via adb getprop.

    Returns only the props that produced a non-empty value, so a device that
    is momentarily unreachable keeps whatever the registry already knows.
    """
    props = {}
    for key, prop in DEVICE_PROPS.items():
        value = _adb(serial, "shell", "getprop", prop)
        if value:
            props[key] = value
    return props


def collect_hardware_details(serial):
    """Gather SoC, RAM, app memory, and Google TTS package version via adb."""
    soc = _adb(serial, "shell", "getprop", "ro.board.platform") or _adb(
        serial, "shell", "getprop", "ro.hardware"
    )
    meminfo = _adb(serial, "shell", "cat", "/proc/meminfo")
    ram_gb = None
    m = re.search(r"MemTotal:\s+(\d+)\s+kB", meminfo)
    if m:
        ram_gb = round(int(m.group(1)) / (1024 * 1024), 1)

    app_mem = _adb(serial, "shell", "dumpsys", "meminfo", "dev.local.wyomingbridge")
    app_ram_mb = None
    m2 = re.search(r"TOTAL PSS:\s+(\d+)", app_mem)
    if m2:
        app_ram_mb = round(int(m2.group(1)) / 1024, 1)

    tts_pkg = _adb(serial, "shell", "dumpsys", "package", "com.google.android.tts")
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


def collect_device_telemetry(serial):
    """Gather APK version, battery, airplane mode, network, CPU load, and RAM."""
    pkg = _adb(serial, "shell", "dumpsys", "package", "dev.local.wyomingbridge")
    vn = re.search(r"versionName=([^\s]+)", pkg)
    vc = re.search(r"versionCode=(\d+)", pkg)
    if vn and vc:
        apk_version = f"{vn.group(1)} ({vc.group(1)})"
    elif vn:
        apk_version = vn.group(1)
    else:
        apk_version = "?"

    bat = _adb(serial, "shell", "dumpsys", "battery")
    lvl = re.search(r"level:\s*(\d+)", bat)
    temp = re.search(r"temperature:\s*(\d+)", bat)
    usb = re.search(r"USB powered:\s*(true|false)", bat)
    ac = re.search(r"AC powered:\s*(true|false)", bat)
    charge_opt = _adb(serial, "shell", "settings", "get", "secure", "charge_optimization_mode")
    power_src = "USB" if (usb and usb.group(1) == "true") else ("AC" if (ac and ac.group(1) == "true") else "Battery")
    battery_level = int(lvl.group(1)) if lvl else None
    battery_temp_c = round(int(temp.group(1)) / 10.0, 1) if temp else None

    airplane_raw = _adb(serial, "shell", "settings", "get", "global", "airplane_mode_on")
    airplane_mode = airplane_raw == "1"

    routes = _adb(serial, "shell", "ip", "route", "show", "default")
    if not routes:
        network = "Offline"
    elif "wlan" in routes:
        network = "Wi-Fi"
    elif "rmnet" in routes or "ccmni" in routes:
        network = "Mobile"
    else:
        network = "Connected"

    load_raw = _adb(serial, "shell", "cat", "/proc/loadavg")
    cpu_load = load_raw.split()[0] if load_raw else "?"

    meminfo = _adb(serial, "shell", "cat", "/proc/meminfo")
    mt = re.search(r"MemTotal:\s+(\d+)\s+kB", meminfo)
    ma = re.search(r"MemAvailable:\s+(\d+)\s+kB", meminfo)
    ram_total_gb = round(int(mt.group(1)) / (1024 * 1024), 1) if mt else None
    ram_used_gb = (
        round((int(mt.group(1)) - int(ma.group(1))) / (1024 * 1024), 1)
        if (mt and ma)
        else None
    )

    app_mem = _adb(serial, "shell", "dumpsys", "meminfo", "dev.local.wyomingbridge")
    m_pss = re.search(r"TOTAL PSS:\s+(\d+)", app_mem)
    app_ram_mb = round(int(m_pss.group(1)) / 1024, 1) if m_pss else None

    return {
        "apk_version": apk_version,
        "battery_level": battery_level,
        "battery_power": power_src,
        "battery_temp_c": battery_temp_c,
        "charge_limit_80": charge_opt == "2",
        "airplane_mode": airplane_mode,
        "network": network,
        "cpu_load": cpu_load,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "app_ram_mb": app_ram_mb,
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


def _synthesize_pcm(text, voice_id=None, tts_port=TTS_PORT, timeout=15):
    """Synthesize text via Wyoming TTS and return (pcm, rate, width, channels, ttfb_ms, total_ms, chunks, dups)."""
    pcm = bytearray()
    chunks = []
    rate = 24000
    width = 2
    channels = 1
    ttfb_ms = None
    total_ms = None
    t0 = time.monotonic()
    with socket.create_connection((WYOMING_HOST, tts_port), timeout=timeout) as s:
        s.settimeout(timeout)
        f = s.makefile("rb")
        synth_data = {"text": text}
        if voice_id:
            synth_data["voice"] = {"name": voice_id}
        _wyoming_send(s, "synthesize", synth_data)
        while True:
            etype, data, payload = _wyoming_read(f)
            if etype is None:
                raise RuntimeError("EOF before audio-stop")
            if etype == "audio-start":
                ttfb_ms = round((time.monotonic() - t0) * 1000)
                rate = data.get("rate", 24000)
                width = data.get("width", 2)
                channels = data.get("channels", 1)
            elif etype == "audio-chunk":
                pcm.extend(payload)
                chunks.append(payload)
            elif etype == "audio-stop":
                total_ms = round((time.monotonic() - t0) * 1000)
                break
            elif etype == "error":
                raise RuntimeError(data.get("text", "TTS error"))
    nz = [hashlib.md5(c).hexdigest() for c in chunks if any(b != 0 for b in c)]
    dups = len(nz) - len(set(nz))
    return bytes(pcm), rate, width, channels, ttfb_ms, total_ms, len(chunks), dups


def _pcm_to_wav(pcm_bytes, rate=24000, width=2, channels=1):
    """Wrap raw PCM bytes in a standard 44-byte RIFF/WAVE header."""
    byte_rate = rate * channels * width
    block_align = channels * width
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(pcm_bytes),
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        rate,
        byte_rate,
        block_align,
        width * 8,
        b"data",
        len(pcm_bytes),
    )
    return header + pcm_bytes


def _preview_phrase(lang):
    if lang in BENCHMARK_PHRASES:
        return BENCHMARK_PHRASES[lang]
    prefix = (lang or "").split("-")[0].lower()
    for k, phrase in BENCHMARK_PHRASES.items():
        if k.split("-")[0].lower() == prefix:
            return phrase
    return "Hello, this is a voice preview."


def synthesize_preview(serial=None, voice_id=None, lang=None):
    """Synthesize a short sample phrase in the requested voice and return WAV bytes."""
    tts_port = TTS_PORT
    if serial:
        for entry in _read_registry():
            if entry.get("serial") == serial and entry.get("tts_port"):
                tts_port = entry["tts_port"]
                break
    phrase = _preview_phrase(lang)
    pcm, rate, width, channels, _, _, _, _ = _synthesize_pcm(
        phrase, voice_id=voice_id, tts_port=tts_port
    )
    if not pcm:
        raise RuntimeError("Empty audio returned")
    return _pcm_to_wav(pcm, rate=rate, width=width, channels=channels)


def _benchmark_one(lang, phrase, voice_id=None, stt_port=STT_PORT, tts_port=TTS_PORT):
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
    pcm = b""
    try:
        pcm, rate, _, _, ttfb_ms, total_ms, n_chunks, dups = _synthesize_pcm(
            phrase, voice_id=voice_id, tts_port=tts_port
        )
        res["tts_ttfb_ms"] = ttfb_ms
        res["tts_total_ms"] = total_ms
        res["tts_rate"] = rate
        res["tts_chunks"] = n_chunks
        res["tts_dups"] = dups
        res["tts_ok"] = len(pcm) > 0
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
            with socket.create_connection((WYOMING_HOST, stt_port), timeout=20) as s:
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


def format_compatibility_report(device, hw, results):
    """Build a Markdown table row and pre-filled GitHub issue URL for one device."""
    model = " ".join(
        p for p in (device.get("manufacturer", ""), device.get("model", "")) if p
    ).strip() or "Unknown device"
    android = device.get("android", "?")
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
    return {"markdown_row": md_row, "github_issue_url": issue_url, "body": body}


def _benchmark_device(device):
    """Run the loopback benchmark against one device's own forward ports."""
    stt_port = device.get("stt_port") or STT_PORT
    tts_port = device.get("tts_port") or TTS_PORT
    hw = collect_hardware_details(device.get("serial", ""))
    langs = device.get("stt_languages") or ["en-US"]
    tts_voices = device.get("tts_voices") or []

    results = []
    for lang in langs:
        phrase = BENCHMARK_PHRASES.get(
            lang, "Hello, this is a test of the speech output."
        )
        voice_id = _pick_voice_for_lang(tts_voices, lang)
        res = _benchmark_one(lang, phrase, voice_id, stt_port, tts_port)
        stt_err = res.get("stt_error", "")
        if "not installed" in stt_err or "error 12" in stt_err or "error 13" in stt_err:
            continue
        results.append(res)

    report = format_compatibility_report(device, hw, results)
    return {
        "device": device,
        "hardware": hw,
        "results": results,
        **report,
    }


def _read_supertonic_status():
    try:
        with open(SUPERTONIC_STATUS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_device_supertonic(serial):
    raw = _adb(serial, "shell", f"run-as {PACKAGE} cat files/supertonic/benchmark.json")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def rebenchmark_supertonic(serial=None):
    """Clear cached Supertonic benchmark result(s) and trigger re-evaluation."""
    devices = _read_registry()
    if serial:
        devices = [d for d in devices if d.get("serial") == serial]
    triggered = []
    for dev in devices:
        dev_serial = dev.get("serial", "")
        if not dev_serial:
            continue
        _adb(dev_serial, "shell", f"run-as {PACKAGE} rm -f files/supertonic/benchmark.json")
        # Calling describe on the phone's TTS port triggers runSelfTestIfNeeded()
        _describe(dev.get("tts_port") or TTS_PORT)
        triggered.append(dev_serial)
    _cache["ts"] = 0.0
    return {"triggered": triggered}


def run_benchmark(serial=None):
    """Benchmark one device (serial) or every connected device sequentially."""
    rebenchmark_supertonic(serial)
    devices = _read_registry()
    if serial:
        devices = [d for d in devices if d.get("serial") == serial]
    reports = []
    for device in devices:
        # Refresh capabilities so the benchmark uses current languages/voices.
        stt_info = _describe(device.get("stt_port") or STT_PORT)
        tts_info = _describe(device.get("tts_port") or TTS_PORT)
        enriched = dict(device)
        # The registry only carries serial/model/ports; the compatibility
        # report needs manufacturer + Android version, which come from adb.
        enriched.update(_device_props(device.get("serial", "")))
        enriched["stt_languages"] = _parse_stt_languages(stt_info)
        enriched["tts_voices"] = _parse_tts_voices(tts_info)
        reports.append(_benchmark_device(enriched))

    if not reports:
        return {"devices": [], "markdown_row": "", "github_issue_url": ""}
    if len(reports) == 1:
        return {"devices": reports, **reports[0]}
    # Multi-device: merge the per-device rows into one report.
    rows = "\n".join(r["markdown_row"] for r in reports)
    body = "\n".join(r["body"] for r in reports)
    title = f"Compatibility report: {len(reports)} devices"
    issue_url = (
        f"{REPO_ISSUES_URL}?title={urllib.parse.quote(title)}"
        f"&body={urllib.parse.quote(body)}"
    )
    return {
        "devices": reports,
        "markdown_row": rows,
        "github_issue_url": issue_url,
    }


def collect():
    """Gather per-device + aggregated status. Never raises."""
    status = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "devices": [],
        "stt_up": False,
        "tts_up": False,
        "stt_languages": [],
        "tts_voices": [],
        "usb_hints": [],
    }

    router_state = _read_router_state()

    all_langs = set()
    all_voices = []
    for entry in _read_registry():
        serial = entry.get("serial", "")
        if not serial:
            continue
        dev_status = {
            "serial": serial,
            "model": entry.get("model", "?"),
            "stt_port": entry.get("stt_port"),
            "tts_port": entry.get("tts_port"),
            "device_connected": True,
            "stt_up": False,
            "tts_up": False,
            "stt_languages": [],
            "tts_voices": [],
        }
        state = router_state.get(serial, {})
        dev_status["stt_busy"] = state.get("stt_busy", 0)
        dev_status["tts_busy"] = state.get("tts_busy", 0)

        for key, prop in DEVICE_PROPS.items():
            dev_status[key] = _adb(serial, "shell", "getprop", prop)
        dev_status["telemetry"] = collect_device_telemetry(serial)
        dev_status["supertonic"] = _read_device_supertonic(serial)

        stt_info = _describe(entry.get("stt_port") or STT_PORT)
        if stt_info:
            dev_status["stt_up"] = True
            dev_status["stt_languages"] = _parse_stt_languages(stt_info)
            all_langs.update(dev_status["stt_languages"])

        tts_info = _describe(entry.get("tts_port") or TTS_PORT)
        if tts_info:
            dev_status["tts_up"] = True
            dev_status["tts_voices"] = _parse_tts_voices(tts_info)
            all_voices.extend(dev_status["tts_voices"])

        status["devices"].append(dev_status)

    # Aggregated endpoint health via the router's public ports.
    if _describe(STT_PORT):
        status["stt_up"] = True
    if _describe(TTS_PORT):
        status["tts_up"] = True

    status["stt_languages"] = sorted(all_langs)
    # Deduplicate aggregated voices by id.
    seen = set()
    for v in all_voices:
        if v["id"] and v["id"] not in seen:
            seen.add(v["id"])
            status["tts_voices"].append(v)

    status["supertonic"] = _read_supertonic_status()

    # Phones physically connected on USB but not usable via ADB (USB
    # debugging off / not authorized): surfaced as a warning card.
    try:
        status["usb_hints"] = usb_hint.scan()
    except Exception:
        status["usb_hints"] = []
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


def _device_card(dev):
    """Render one device card (model, serial, busy/idle, languages, voices)."""
    model = " ".join(
        p for p in (dev.get("manufacturer", ""), dev.get("model", "")) if p
    ).strip() or dev.get("model") or "Android device"
    serial = html.escape(str(dev.get("serial", "?")))
    android = dev.get("android", "?")
    stt_busy = dev.get("stt_busy", 0)
    tts_busy = dev.get("tts_busy", 0)
    busy = stt_busy > 0 or tts_busy > 0
    state_chip = _chip(
        "busy" if busy else "idle",
        "#e65100" if busy else "#2E7D32",
    )
    up_chip = (
        _chip("STT up", "#1b5e20")
        if dev.get("stt_up")
        else _chip("STT down", "#b71c1c")
    ) + (
        _chip("TTS up", "#0d47a1") if dev.get("tts_up") else _chip("TTS down", "#b71c1c")
    )
    busy_detail = ""
    if busy:
        busy_detail = f'<div class="muted" style="margin-top:6px">Active sessions: STT {stt_busy} · TTS {tts_busy}</div>'

    stt_chips = "".join(_chip(lang, "#1b5e20") for lang in dev.get("stt_languages", []))
    if not stt_chips:
        stt_chips = '<span class="muted">none installed</span>'

    by_lang = {}
    for v in dev.get("tts_voices", []):
        by_lang.setdefault(v["lang"], []).append(v)
    tts_blocks = []
    for lang in sorted(by_lang):
        voices = sorted(by_lang[lang], key=lambda v: -v.get("quality", 0))
        buttons = "".join(
            f'<button class="btn sec" style="padding:2px 8px;font-size:12px;margin:3px 6px 3px 0" '
            f'data-serial="{serial}" data-voice="{html.escape(str(v.get("id", "")))}" '
            f'data-lang="{html.escape(str(lang))}" onclick="previewVoice(this)">'
            f'▶ {html.escape(v["name"])}</button>'
            for v in voices
        )
        tts_blocks.append(
            f'<div class="lang">{_chip(f"{lang} · {len(voices)}", "#0d47a1")}'
            f'<div class="names">{buttons}</div></div>'
        )
    tts_html = "".join(tts_blocks) or '<span class="muted">none installed</span>'

    tel = dev.get("telemetry", {})
    tel_parts = []
    if tel.get("apk_version"):
        tel_parts.append(f'APK {html.escape(str(tel["apk_version"]))}')
    if tel.get("battery_level") is not None:
        bat_s = f'Battery {tel["battery_level"]}% ({html.escape(str(tel.get("battery_power", "?")))}'
        if tel.get("battery_temp_c") is not None:
            bat_s += f', {tel["battery_temp_c"]}°C'
        if tel.get("charge_limit_80"):
            bat_s += ', 80% limit'
        bat_s += ')'
        tel_parts.append(bat_s)
    if "airplane_mode" in tel:
        tel_parts.append(f'Airplane {"on" if tel["airplane_mode"] else "off"}')
    if tel.get("network"):
        tel_parts.append(f'Net {html.escape(str(tel["network"]))}')
    if tel.get("cpu_load") and tel["cpu_load"] != "?":
        tel_parts.append(f'Load {html.escape(str(tel["cpu_load"]))}')
    if tel.get("ram_used_gb") is not None and tel.get("ram_total_gb") is not None:
        ram_s = f'RAM {tel["ram_used_gb"]}/{tel["ram_total_gb"]} GB'
        if tel.get("app_ram_mb") is not None:
            ram_s += f' (App {tel["app_ram_mb"]} MB)'
        tel_parts.append(ram_s)
    tel_html = (
        f'<div class="muted" style="margin-top:4px">{" · ".join(tel_parts)}</div>'
        if tel_parts
        else ""
    )

    sup = dev.get("supertonic") or {}
    sup_state = sup.get("status", "")
    sup_rtf = sup.get("rtf")
    sup_html = ""
    if sup_state == "ready":
        rtf_txt = f" (RTF {sup_rtf:.2f})" if isinstance(sup_rtf, (int, float)) else ""
        sup_html = f'<div class="muted" style="margin-top:4px">{_chip("Supertonic 3 ready" + rtf_txt, "#2E7D32")}</div>'
    elif sup_state in ("pending", "benchmarking"):
        sup_html = f'<div class="muted" style="margin-top:4px">{_chip("Supertonic 3 benchmarking…", "#f57c00")} <span class="muted">Voices appear once RTF &lt; 1.0 passes.</span></div>'
    elif sup_state == "too_slow":
        rtf_txt = f" (RTF {sup_rtf:.2f})" if isinstance(sup_rtf, (int, float)) else ""
        sup_html = f'<div class="muted" style="margin-top:4px">{_chip("Supertonic 3 too slow" + rtf_txt, "#b71c1c")} <span class="muted">Hidden in HA — re-run benchmark or click Retry to re-evaluate.</span></div>'
    elif sup_state == "failed":
        err = html.escape(str(sup.get("error") or "unknown error"))
        sup_html = f'<div class="muted" style="margin-top:4px">{_chip("Supertonic 3 failed", "#b71c1c")} <span class="muted">{err} — click Retry to re-evaluate.</span></div>'

    return f"""
  <div class="card">
    <h2>Device {state_chip}</h2>
    <div><b>{html.escape(model)}</b> <span class="muted">(Android {html.escape(str(android))})</span></div>
    <div class="muted" style="margin-top:4px">Serial {serial} · STT :{dev.get("stt_port")} · TTS :{dev.get("tts_port")}</div>
    {tel_html}
    <div class="svc" style="margin-top:8px">{up_chip}</div>
    {sup_html}
    {busy_detail}
    <div style="margin-top:10px"><b class="muted" style="font-size:12px">STT LANGUAGES</b><div style="margin-top:4px">{stt_chips}</div></div>
    <div style="margin-top:10px"><b class="muted" style="font-size:12px">TTS VOICES</b>{tts_html}</div>
    <div style="margin-top:12px">
      <button class="btn sec" onclick="runBenchmark('{serial}')">Benchmark this device</button>
      <button class="btn sec" onclick="rebenchSupertonic('{serial}')">Retry Supertonic</button>
    </div>
  </div>"""


def render_html(status):
    devices = status.get("devices", [])
    if devices:
        device_line = f"{len(devices)} Android device(s) connected"
    else:
        device_line = "No device connected"

    dot = "#2E7D32" if (status["stt_up"] or status["tts_up"]) else "#9E9E9E"
    svc = [
        f'STT :{STT_PORT} <b>{"up" if status["stt_up"] else "down"}</b>',
        f'TTS :{TTS_PORT} <b>{"up" if status["tts_up"] else "down"}</b>',
    ]

    device_cards = "".join(_device_card(d) for d in devices)
    if not device_cards:
        device_cards = (
            '<div class="card"><h2>Device</h2>'
            '<div class="muted">No device connected</div></div>'
        )

    # Warning card for phones visible on USB but not usable via ADB.
    hint_rows = []
    for h in status.get("usb_hints", []):
        if h.get("status") == "ok":
            continue
        name = h.get("product") or h.get("vendor") or h.get("usb_id") or "Android device"
        if h.get("status") == "unauthorized":
            msg = (
                "Connected but <b>not authorized</b> — confirm the "
                "“Allow USB debugging?” prompt on the phone "
                "(tick “Always allow from this computer”)."
            )
        elif h.get("confidence") == "medium":
            msg = (
                "USB device in <b>MTP mode</b> is not visible via ADB — if it "
                "is an Android phone, enable <b>USB debugging</b> under "
                "Settings → System → Developer options."
            )
        else:
            msg = (
                "USB debugging appears to be <b>OFF</b> — enable it under "
                "<b>Settings → System → Developer options → USB debugging</b>, "
                "then confirm the allow prompt on the phone."
            )
        hint_rows.append(
            f'<div style="margin-top:8px"><b>{html.escape(name)}</b> '
            f'<span class="muted">({html.escape(str(h.get("usb_id", "")))})</span>'
            f'<div class="muted" style="margin-top:2px">{msg}</div></div>'
        )
    hint_card = ""
    if hint_rows:
        hint_card = (
            '<div class="card" style="border-left:4px solid #e65100">'
            "<h2>USB devices without ADB</h2>" + "".join(hint_rows) + "</div>"
        )

    sup_global = status.get("supertonic") or {}
    sup_banner = ""
    if sup_global.get("state") in ("downloading", "installing", "error"):
        border = "#b71c1c" if sup_global.get("state") == "error" else "#f57c00"
        sup_banner = (
            f'<div class="card" style="border-left:4px solid {border}">'
            f'<h2>Supertonic 3 TTS</h2>'
            f'<div class="muted">{html.escape(str(sup_global.get("message") or sup_global.get("state")))}</div>'
            f'<div class="muted" style="margin-top:4px">Supertonic voices stay hidden in Home Assistant until installation and real-time self-test (RTF &lt; 1.0) complete.</div>'
            f'</div>'
        )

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
  <h1><span id="hdr-dot" class="dot"></span> Android Wyoming Voice Bridge</h1>
  <div class="card">
    <h2>Overview</h2>
    <div id="overview-devices">{device_line}</div>
    <div id="overview-svc" class="svc muted" style="margin-top:8px">{' &nbsp; '.join(svc)}</div>
  </div>
  <div id="devices-container">{device_cards}</div>
  <div id="supertonic-container">{sup_banner}</div>
  <div id="hints-container">{hint_card}</div>
  <div class="card">
    <h2>Compatibility &amp; Performance Benchmark</h2>
    <button id="bench-btn" class="btn" onclick="runBenchmark(null)">Run Benchmark (all devices)</button>
    <span id="bench-status" class="muted"></span>
    <div class="muted" style="margin-top:6px; font-size:12px;">Re-running the benchmark also re-evaluates Supertonic 3 real-time eligibility (RTF &lt; 1.0) on each device.</div>
    <div id="bench-out" style="display:none; margin-top:12px;">
      <div id="bench-summary" style="font-size:13px; line-height:1.6;"></div>
      <pre id="bench-md"></pre>
      <button class="btn sec" onclick="copyMd()">Copy Markdown</button>
      <a id="gh-link" class="btn" target="_blank" rel="noopener">Submit to GitHub</a>
    </div>
  </div>
  <div id="foot-updated" class="foot">Updated {html.escape(status.get("updated", ""))} ·
    live-updates every 5 s (paused during benchmark)</div>
  <script>
    const STT_PORT = {STT_PORT};
    const TTS_PORT = {TTS_PORT};
    let benchRunning = false;
    let pollInFlight = false;
    let lastDevicesHtml = null;
    let lastHintsHtml = null;
    let lastSupertonicHtml = null;

    function esc(v) {{
      return String(v == null ? '' : v)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }}

    function chip(text, color) {{
      return '<span class="chip" style="background:' + color + '">' + esc(text) + '</span>';
    }}

    function renderDeviceCard(dev) {{
      const model = [dev.manufacturer || '', dev.model || ''].filter(Boolean).join(' ').trim() || dev.model || 'Android device';
      const serial = String(dev.serial || '?');
      const android = dev.android || '?';
      const sttBusy = dev.stt_busy || 0;
      const ttsBusy = dev.tts_busy || 0;
      const busy = sttBusy > 0 || ttsBusy > 0;
      const stateChip = chip(busy ? 'busy' : 'idle', busy ? '#e65100' : '#2E7D32');
      const upChip =
        (dev.stt_up ? chip('STT up', '#1b5e20') : chip('STT down', '#b71c1c')) +
        (dev.tts_up ? chip('TTS up', '#0d47a1') : chip('TTS down', '#b71c1c'));
      const busyDetail = busy
        ? '<div class="muted" style="margin-top:6px">Active sessions: STT ' + sttBusy + ' · TTS ' + ttsBusy + '</div>'
        : '';

      const sttLangs = dev.stt_languages || [];
      const sttChips = sttLangs.length
        ? sttLangs.map((l) => chip(l, '#1b5e20')).join('')
        : '<span class="muted">none installed</span>';

      const byLang = {{}};
      for (const v of (dev.tts_voices || [])) {{
        (byLang[v.lang] = byLang[v.lang] || []).push(v);
      }}
      const ttsBlocks = Object.keys(byLang).sort().map((lang) => {{
        const voices = byLang[lang].slice().sort((a, b) => (b.quality || 0) - (a.quality || 0));
        const buttons = voices.map((v) =>
          '<button class="btn sec" style="padding:2px 8px;font-size:12px;margin:3px 6px 3px 0" ' +
          'data-serial="' + esc(serial) + '" data-voice="' + esc(v.id || '') + '" ' +
          'data-lang="' + esc(lang) + '" onclick="previewVoice(this)">▶ ' + esc(v.name) + '</button>'
        ).join('');
        return '<div class="lang">' + chip(lang + ' · ' + voices.length, '#0d47a1') +
          '<div class="names">' + buttons + '</div></div>';
      }});
      const ttsHtml = ttsBlocks.join('') || '<span class="muted">none installed</span>';

      const tel = dev.telemetry || {{}};
      const telParts = [];
      if (tel.apk_version) telParts.push('APK ' + esc(tel.apk_version));
      if (tel.battery_level != null) {{
        let bat = 'Battery ' + esc(tel.battery_level) + '% (' + esc(tel.battery_power || '?');
        if (tel.battery_temp_c != null) bat += ', ' + esc(tel.battery_temp_c) + '°C';
        if (tel.charge_limit_80) bat += ', 80% limit';
        bat += ')';
        telParts.push(bat);
      }}
      if ('airplane_mode' in tel) telParts.push('Airplane ' + (tel.airplane_mode ? 'on' : 'off'));
      if (tel.network) telParts.push('Net ' + esc(tel.network));
      if (tel.cpu_load && tel.cpu_load !== '?') telParts.push('Load ' + esc(tel.cpu_load));
      if (tel.ram_used_gb != null && tel.ram_total_gb != null) {{
        let ram = 'RAM ' + esc(tel.ram_used_gb) + '/' + esc(tel.ram_total_gb) + ' GB';
        if (tel.app_ram_mb != null) ram += ' (App ' + esc(tel.app_ram_mb) + ' MB)';
        telParts.push(ram);
      }}
      const telHtml = telParts.length
        ? '<div class="muted" style="margin-top:4px">' + telParts.join(' · ') + '</div>'
        : '';

      const sup = dev.supertonic || {{}};
      let supHtml = '';
      if (sup.status === 'ready') {{
        const rtfTxt = typeof sup.rtf === 'number' ? ' (RTF ' + sup.rtf.toFixed(2) + ')' : '';
        supHtml = '<div class="muted" style="margin-top:4px">' + chip('Supertonic 3 ready' + rtfTxt, '#2E7D32') + '</div>';
      }} else if (sup.status === 'pending' || sup.status === 'benchmarking') {{
        supHtml = '<div class="muted" style="margin-top:4px">' + chip('Supertonic 3 benchmarking…', '#f57c00') + ' Voices appear once RTF &lt; 1.0 passes.</div>';
      }} else if (sup.status === 'too_slow') {{
        const rtfTxt = typeof sup.rtf === 'number' ? ' (RTF ' + sup.rtf.toFixed(2) + ')' : '';
        supHtml = '<div class="muted" style="margin-top:4px">' + chip('Supertonic 3 too slow' + rtfTxt, '#b71c1c') + ' Hidden in HA — re-run benchmark or click Retry to re-evaluate.</div>';
      }} else if (sup.status === 'failed') {{
        supHtml = '<div class="muted" style="margin-top:4px">' + chip('Supertonic 3 failed', '#b71c1c') + ' ' + esc(sup.error || 'unknown error') + ' — click Retry to re-evaluate.</div>';
      }}

      return '<div class="card">' +
        '<h2>Device ' + stateChip + '</h2>' +
        '<div><b>' + esc(model) + '</b> <span class="muted">(Android ' + esc(android) + ')</span></div>' +
        '<div class="muted" style="margin-top:4px">Serial ' + esc(serial) + ' · STT :' + esc(dev.stt_port) + ' · TTS :' + esc(dev.tts_port) + '</div>' +
        telHtml +
        '<div class="svc" style="margin-top:8px">' + upChip + '</div>' +
        supHtml +
        busyDetail +
        '<div style="margin-top:10px"><b class="muted" style="font-size:12px">STT LANGUAGES</b><div style="margin-top:4px">' + sttChips + '</div></div>' +
        '<div style="margin-top:10px"><b class="muted" style="font-size:12px">TTS VOICES</b>' + ttsHtml + '</div>' +
        '<div style="margin-top:12px">' +
          '<button class="btn sec" data-serial="' + esc(serial) + '" onclick="runBenchmark(this.dataset.serial)">Benchmark this device</button>' +
          '<button class="btn sec" data-serial="' + esc(serial) + '" onclick="rebenchSupertonic(this.dataset.serial)">Retry Supertonic</button>' +
        '</div>' +
      '</div>';
    }}

    function renderHintsCard(hints) {{
      const rows = [];
      for (const h of (hints || [])) {{
        if (h.status === 'ok') continue;
        const name = h.product || h.vendor || h.usb_id || 'Android device';
        let msg;
        if (h.status === 'unauthorized') {{
          msg = 'Connected but <b>not authorized</b> — confirm the “Allow USB debugging?” prompt on the phone (tick “Always allow from this computer”).';
        }} else if (h.confidence === 'medium') {{
          msg = 'USB device in <b>MTP mode</b> is not visible via ADB — if it is an Android phone, enable <b>USB debugging</b> under Settings → System → Developer options.';
        }} else {{
          msg = 'USB debugging appears to be <b>OFF</b> — enable it under <b>Settings → System → Developer options → USB debugging</b>, then confirm the allow prompt on the phone.';
        }}
        rows.push('<div style="margin-top:8px"><b>' + esc(name) + '</b> ' +
          '<span class="muted">(' + esc(h.usb_id || '') + ')</span>' +
          '<div class="muted" style="margin-top:2px">' + msg + '</div></div>');
      }}
      if (!rows.length) return '';
      return '<div class="card" style="border-left:4px solid #e65100">' +
        '<h2>USB devices without ADB</h2>' + rows.join('') + '</div>';
    }}

    function renderSupertonicBanner(sup) {{
      if (!sup || (sup.state !== 'downloading' && sup.state !== 'installing' && sup.state !== 'error')) return '';
      const border = sup.state === 'error' ? '#b71c1c' : '#f57c00';
      return '<div class="card" style="border-left:4px solid ' + border + '">' +
        '<h2>Supertonic 3 TTS</h2>' +
        '<div class="muted">' + esc(sup.message || sup.state) + '</div>' +
        '<div class="muted" style="margin-top:4px">Supertonic voices stay hidden in Home Assistant until installation and real-time self-test (RTF &lt; 1.0) complete.</div>' +
        '</div>';
    }}

    function applyStatus(status) {{
      const devices = status.devices || [];
      document.getElementById('hdr-dot').style.background =
        (status.stt_up || status.tts_up) ? '#2E7D32' : '#9E9E9E';
      document.getElementById('overview-devices').textContent = devices.length
        ? devices.length + ' Android device(s) connected'
        : 'No device connected';
      document.getElementById('overview-svc').innerHTML =
        'STT :' + STT_PORT + ' <b>' + (status.stt_up ? 'up' : 'down') + '</b>' +
        ' &nbsp; ' +
        'TTS :' + TTS_PORT + ' <b>' + (status.tts_up ? 'up' : 'down') + '</b>';

      const devHtml = devices.length
        ? devices.map(renderDeviceCard).join('')
        : '<div class="card"><h2>Device</h2><div class="muted">No device connected</div></div>';
      if (devHtml !== lastDevicesHtml) {{
        document.getElementById('devices-container').innerHTML = devHtml;
        lastDevicesHtml = devHtml;
      }}

      const supBannerHtml = renderSupertonicBanner(status.supertonic);
      if (supBannerHtml !== lastSupertonicHtml) {{
        document.getElementById('supertonic-container').innerHTML = supBannerHtml;
        lastSupertonicHtml = supBannerHtml;
      }}

      const hintsHtml = renderHintsCard(status.usb_hints);
      if (hintsHtml !== lastHintsHtml) {{
        document.getElementById('hints-container').innerHTML = hintsHtml;
        lastHintsHtml = hintsHtml;
      }}

      document.getElementById('foot-updated').textContent =
        'Updated ' + (status.updated || '') + ' · live-updates every 5 s (paused during benchmark)';
    }}

    async function pollStatus() {{
      if (benchRunning || pollInFlight || document.hidden) return;
      pollInFlight = true;
      try {{
        const resp = await fetch('status.json', {{ cache: 'no-store' }});
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        const data = await resp.json();
        applyStatus(data);
      }} catch (e) {{
        document.getElementById('foot-updated').textContent =
          'Live-update error (' + e.message + ') · retrying in 5 s';
      }} finally {{
        pollInFlight = false;
      }}
    }}

    setInterval(pollStatus, 5000);
    document.addEventListener('visibilitychange', () => {{
      if (!document.hidden) pollStatus();
    }});

    async function runBenchmark(serial) {{
      benchRunning = true;
      const btn = document.getElementById('bench-btn');
      const st = document.getElementById('bench-status');
      const out = document.getElementById('bench-out');
      btn.disabled = true;
      st.textContent = serial
        ? 'Running TTS + STT benchmark for ' + serial + '...'
        : 'Running TTS + STT benchmark for all devices...';
      try {{
        const url = serial ? 'benchmark?serial=' + encodeURIComponent(serial) : 'benchmark';
        const resp = await fetch(url, {{ method: 'POST' }});
        const data = await resp.json();
        const lines = [];
        for (const rep of (data.devices || [])) {{
          const dev = rep.device || {{}};
          const hw = rep.hardware || {{}};
          lines.push('<div style="margin-top:8px"><b>' + esc(dev.model || dev.serial || 'Device') +
            '</b> <span class="muted">(' + esc(dev.serial || '') + ')</span> · SoC/RAM: ' + esc(hw.soc) +
            (hw.ram_gb ? ' / ' + esc(hw.ram_gb) + ' GB' : '') + ' · App RAM: ' + esc(hw.app_ram_mb || '?') + ' MB</div>');
          for (const r of (rep.results || [])) {{
            lines.push('<div>&nbsp;&nbsp;<b>' + esc(r.language) + '</b> (' + esc(r.voice) + '): ' +
              'TTS ' + (r.tts_ok ? esc(r.tts_total_ms) + ' ms (TTFB ' + esc(r.tts_ttfb_ms) + ' ms, ' + esc(r.tts_dups) + ' dups)' : 'Failed: ' + esc(r.tts_error)) +
              ' · STT ' + (r.stt_ok ? esc(r.stt_ms) + ' ms ("' + esc(r.stt_transcript) + '")' : 'Failed: ' + esc(r.stt_error)) + '</div>');
          }}
        }}
        document.getElementById('bench-summary').innerHTML = lines.join('');
        document.getElementById('bench-md').textContent = data.markdown_row;
        document.getElementById('gh-link').href = data.github_issue_url;
        out.style.display = 'block';
        st.textContent = 'Done.';
      }} catch (e) {{
        st.textContent = 'Error: ' + e;
      }} finally {{
        btn.disabled = false;
        benchRunning = false;
      }}
    }}
    async function rebenchSupertonic(serial) {{
      const st = document.getElementById('bench-status');
      st.textContent = 'Triggering Supertonic 3 re-evaluation for ' + (serial || 'all devices') + '...';
      try {{
        const url = serial ? 'supertonic-rebench?serial=' + encodeURIComponent(serial) : 'supertonic-rebench';
        const resp = await fetch(url, {{ method: 'POST' }});
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        st.textContent = 'Supertonic 3 re-evaluation triggered.';
        setTimeout(pollStatus, 1000);
      }} catch (e) {{
        st.textContent = 'Error: ' + e;
      }}
    }}

    function copyMd() {{
      navigator.clipboard.writeText(document.getElementById('bench-md').textContent);
      document.getElementById('bench-status').textContent = 'Copied!';
    }}

    let previewAudio = null;
    function previewVoice(btn) {{
      if (previewAudio) {{
        previewAudio.pause();
        previewAudio = null;
      }}
      const serial = btn.dataset.serial || '';
      const voice = btn.dataset.voice || '';
      const lang = btn.dataset.lang || '';
      const url = 'tts-preview?serial=' + encodeURIComponent(serial) +
        '&voice=' + encodeURIComponent(voice) +
        '&lang=' + encodeURIComponent(lang);
      btn.disabled = true;
      const audio = new Audio(url);
      previewAudio = audio;
      const reset = () => {{ btn.disabled = false; }};
      audio.addEventListener('ended', reset);
      audio.addEventListener('error', reset);
      audio.play().catch(reset);
    }}
  </script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype, status=200):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/status.json"):
            self._send(json.dumps(get_status()), "application/json")
        elif self.path.startswith("/tts-preview"):
            q = self._query_params()
            try:
                wav = synthesize_preview(
                    serial=q.get("serial", [None])[0],
                    voice_id=q.get("voice", [None])[0],
                    lang=q.get("lang", [None])[0],
                )
                self._send(wav, "audio/wav")
            except Exception as e:
                self._send(json.dumps({"error": str(e)}), "application/json", status=502)
        elif self.path.startswith("/benchmark"):
            self._send(json.dumps(run_benchmark(self._serial_param())), "application/json")
        else:
            self._send(render_html(get_status()), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path.startswith("/benchmark"):
            self._send(json.dumps(run_benchmark(self._serial_param())), "application/json")
        elif self.path.startswith("/supertonic-rebench"):
            self._send(json.dumps(rebenchmark_supertonic(self._serial_param())), "application/json")
        else:
            self.send_error(404)

    def _query_params(self):
        query = urllib.parse.urlparse(self.path).query
        return urllib.parse.parse_qs(query)

    def _serial_param(self):
        return self._query_params().get("serial", [None])[0]

    def log_message(self, fmt, *args):  # keep the add-on log clean
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
