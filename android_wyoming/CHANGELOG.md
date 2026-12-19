## 1.3.11

- Label Supertonic 3 voices with gender (`Supertonic 3 · Female 1–5 (<locale>)` for `s0`–`s4`, `Supertonic 3 · Male 1–5 (<locale>)` for `s5`–`s9`).

## 1.3.10

- Fix `wyoming-router.py` dropping `"installed": True` and `"description"` from aggregated TTS voices in `describe` responses (fixes `TypeError: TtsVoice.__init__() missing 1 required positional argument: 'installed'` on Home Assistant Wyoming reload and restores human-readable voice descriptions including Supertonic 3 voices).

## 1.3.9

- Fix Supertonic 3 self-test always reporting `"Model files missing"`: `getOrCreate()` now checks `hasModelFiles(context)` instead of `isAvailable(context)` (which requires `status == "ready"` and therefore returned `false` during the self-test).

## 1.3.8

- **Automatic Supertonic 3 provisioning with `RTF < 0.8` real-time gate:** remove the manual `enable_supertonic` option; download and push Supertonic 3 INT8 (~122 MB, cached in `/data`) asynchronously in the background without blocking Google STT/TTS. Each phone runs a one-time self-test (`files/supertonic/benchmark.json`), and the 20 Supertonic voices only appear in Home Assistant once **`RTF < 0.8`** passes (~20% headroom against jitter/throttling).
- **Status page:** live Supertonic download/install/error banner, per-device status chip (`ready`, `benchmarking…`, `too slow`, `failed`), and a **Retry Supertonic** button (`POST /supertonic-rebench`). Re-running the compatibility benchmark also re-evaluates Supertonic 3.
- **Closing expression-tag fix:** strip accidental closing/self-closing tags (e.g. `</laugh>`, `<breath/>`) before Google TTS and closing tags before Supertonic 3; add a copy-paste Assist system prompt snippet to `README.md`.

## 1.3.7

- Enable `RecognizerIntent.EXTRA_ENABLE_FORMATTING` (`FORMATTING_OPTIMIZE_LATENCY`) in `SttHandler` (live recognition and `testMic` diagnostic) for automatic punctuation and capitalization on Android 13+ (#68).

## 1.3.6

- Strip all 10 Supertonic 3 inline expression tags (`<laugh>`, `<sigh>`, `<breath>`, `<surprise>`, `<scream>`, `<throatclear>`, `<sad>`, `<angry>`, `<cough>`, `<yawn>`) before Google TTS synthesis (`SupertonicTtsEngine.kt`).
- Document `enable_supertonic`, all 10 supported expression tags, and automatic Google TTS tag stripping in `README.md`.

## 1.3.5

- Add optional **Supertonic 3 INT8** on-device TTS (`sherpa-onnx` v2.0.4, Apache-2.0) alongside Google TTS, controlled via `enable_supertonic` in the add-on config and selectable in Home Assistant via `supertonic-de-DE-s0..s9` / `supertonic-en-US-s0..s9` (#26, #64).
- Strip inline expression tags (`<laugh>`, `<breath>`, `<sigh>`) before Google TTS synthesis while preserving them for Supertonic 3.
- Add Supertonic 3 INT8 benchmarks (Pixel 10 Pro XL & Pixel 8 Pro) and DE/EN audio samples under `docs/findings/` (#61–#63).

## 1.3.4

- Watchdog (`run.sh`): restart `BridgeService` automatically when `pidof dev.local.wyomingbridge` is empty, run `expose_adb_port` check before `sync_devices`, and silence bare `adb forward` port output (#51, #52).
- `wyoming-router.py`: prefix log lines with `[HH:MM:SS]` (#52).
- `SttHandler.kt`: guard late `onError()` after `finalResultSent = true` and destroy/recreate `SpeechRecognizer` after `ERROR_SERVER_DISCONNECTED` (11) or `ERROR_CLIENT` (5) (#53, #54).
- Add on-device STT/TTS evaluation findings and Public Domain audio samples under `docs/findings/` (#53, #55–#59).

## 1.3.3

- Add in-app STT/TTS performance & resource statistics (`BridgeStats`, UI card with PSS/heap/CPU) (#47).
- Replace full-page 5 s `location.reload()` on the Ingress status page with flicker-free `fetch('status.json')` polling (#48).
- Add Google TTS gender labels (`VoiceNaming`) and `▶` voice preview buttons in both the Android app and the Ingress status page (`/tts-preview`) (#49).
- Fix `gh release create --repo` in `builder.yaml` so tag releases publish cleanly.

## 1.3.2

- Fix `ModelManager.checkSupport` running off the main thread (`SpeechRecognizer` main-thread requirement).
- Track `listeningSession` in `SttHandler` so `describe`-only probe connections cannot steal `session` or abort an active STT stream on disconnect.
- Log the installed bridge APK version per device in `run.sh` and display APK version, battery, airplane mode, network state, CPU load, and RAM usage on the Ingress status page (`status-server.py`).

## 1.3.1

- **STT language list now reflects what is actually installed on-device:** the Android app's `describe` reported a hardcoded list of 12 languages regardless of the installed offline packs, so the status page and Home Assistant showed languages that would fail with `error 12/13`. The app now queries `checkRecognitionSupport` and reports only `installedOnDeviceLanguages` (cached, refreshed at startup and at most every 30 s so packs installed at runtime appear without a restart).
- **Fix a stale-disconnect race in the STT handler:** `WyomingServer` shares one `SttHandler` across connections; a disconnecting older session no longer stops a newer session that has already taken over (its audio pipe was closed mid-stream, causing `write interrupted by close()`).
- **Compatibility benchmark reports the Android version:** `run_benchmark()` now enriches each device with `getprop` (manufacturer, Android version, build) like the status page does, instead of showing `?`.

## 1.3.0

- **USB-level device hints for any Android phone:** a phone with USB debugging disabled still enumerates on USB (MTP/charge mode) but never appears in `adb devices`. The new `usb_hint.py` detects phone-like USB devices in a vendor-independent way — MTP/PTP interface (class `06`/`01`), ADB interface (class `ff`/`42`), "android" in the USB strings, or a curated vendor list (Google, Samsung, HTC, Huawei, Honor, Motorola/Lenovo, OnePlus, Xiaomi, Oppo/Realme, Vivo, Sony, ASUS, LG) — and classifies each as `ok`, `unauthorized` (ADB interface present, prompt pending) or `no_adb_interface` (USB debugging off). The watchdog logs actionable hints on change, and the Ingress status page shows a "USB devices without ADB" warning card.

## 1.2.0

- **Multi-Android-device support (issue #25):** connect several phones at the same time.
  - `run.sh` enumerates all `device`-state serials, scopes every `adb` call with `-s <serial>`, assigns stable per-device forward ports (STT `25300+idx`, TTS `25200+idx`, persisted in `/data/wyoming_ports.json`) and maintains a live device registry (`/tmp/wyoming_devices.json`). USB hot-plug is handled per device without disrupting the other active phones.
  - New `wyoming-router.py` replaces the socat proxies: it serves the aggregated STT (`:10300`) / TTS (`:10200`) endpoints, aggregates `describe` responses (deduplicated language/voice union across phones), routes `transcribe`/`synthesize` to an idle, capability-matched phone, queues briefly when all matching phones are busy and fails over when a backend is unreachable. Per-device busy/health state is mirrored to `/tmp/wyoming_router_state.json`.
  - Ingress status page shows one card per phone (model, Android version, serial, busy/idle, per-device languages/voices); the Compatibility & Performance Benchmark runs per device or across all connected devices.
  - Android app: no changes required.
- Use a **powered USB hub** for multi-phone setups (see README/DOCS).

## 1.1.12

- Skip unsupported STT languages (`Recognition error 12` / `ERROR_LANGUAGE_NOT_SUPPORTED`, e.g. `pt-PT`) in the multi-language benchmark alongside uninstalled packs (`error 13`).

## 1.1.11

- Run the Ingress compatibility benchmark automatically across all installed STT/TTS languages (skipping languages whose offline STT pack is not installed on-device) and summarize per-language latencies in the report.

## 1.1.10

- Fix STT benchmark phrase and `audio-start` settle delay (`200 ms`) in `status-server.py` (verified 3/3 locally against Pixel 8 Pro).

## 1.1.9

- Fix STT benchmark in `status-server.py`: add 250 ms leading / 1000 ms trailing silence and stream at 1x real-time (`64 ms` per 2048-byte chunk) so Soda's VAD locks onto the speech reliably.

## 1.1.8

- Fix STT benchmark in `status-server.py`: pace `audio-chunk` streaming (`30 ms` per 2048-byte chunk after a `50 ms` `audio-start` settle) instead of bursting all audio in `<1 ms`, preventing `Recognition error 5`.

## 1.1.7

- Add **Compatibility & Performance Benchmark** button to the Ingress status page (`status-server.py`): collects SoC/RAM/Google TTS version via ADB, benchmarks live TTS TTFB/total latency/duplicates and STT loopback latency, and generates a Markdown row + pre-filled **Submit to GitHub** issue link.

## 1.1.6

- Re-initialize the Android `TextToSpeech` engine and retry once on `ERROR_SERVICE` (`-4`) or `synthesizeToFile` errors (e.g. after connectivity / airplane mode changes).

## 1.1.5

- Security/network: disable host port publishing for `10300` (STT) and `10200` (TTS) by default (`null` in `config.yaml`). Home Assistant Core continues to use the internal container network, while host ports can still be enabled in the add-on's Network settings for debugging.
- Document `10300`/`10200` host ports and `5037` (`expose_adb_port`) as debug options.

## 1.1.4

- Fix STT premature termination: do not emit Wyoming `transcript` events on `onPartialResults` (Home Assistant treats the first `transcript` event as final and aborts the stream).

## 1.1.3

- Fix TTS garbled/stuttered audio: copy each 4096-byte `audio-chunk` buffer before asynchronous socket writes in `TtsHandler` to eliminate buffer-reuse races.

## 1.1.2

- Fix TTS WAV streaming (`offset < 0` error): stop WAV chunk parsing at the `data` chunk and handle zero-sized `data` chunks as streaming to EOF.

## 1.1.1

- Fix TTS voice parsing on the Ingress status page.
- Add `default_language` dropdown list in add-on configuration.

## 1.1.0

- Add Ingress status page ("Voice Bridge Status") showing connected Android device, available STT languages, and offline TTS voices.

## 1.0.1

- Use a stable committed debug keystore for APK signing and fall back to uninstall+reinstall on signature mismatch.

## 1.0.0

- Initial release: USB/ADB Android Wyoming STT + TTS bridge with optional ADB port exposure (`expose_adb_port`).
