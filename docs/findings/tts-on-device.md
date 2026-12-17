# Findings: On-Device Neural TTS Evaluation (Kokoro-82M & Piper VITS Thorsten)

Related issue: [#26](https://github.com/aduewel/ha-android-wyoming-addon/issues/26)

## Setup Evaluated
- **Device:** Google Pixel 10 Pro XL (`mustang` / `laguna`, Android 17)
- **Runtime:** `sherpa-onnx` `v2.0.4` (`sherpa-onnx-2.0.4.aar`, `numThreads = 4`)
- **Models tested:**
  1. **Kokoro-82M INT8** (`kokoro-int8-multi-lang-v1_1`, `model.int8.onnx` `109 MB` + `voices.bin` `51 MB`, 24 kHz)
  2. **Piper VITS German Thorsten Medium INT8** (`vits-piper-de_DE-thorsten-medium-int8`, `de_DE-thorsten-medium.onnx` `18 MB`, 22.05 kHz, invoked via `GenerationConfig.phonemeCodepoints`)

---

## 1. Benchmark Results (Pixel 10 Pro XL)

| Engine / Model | Model Size | Init | Warm Synthesis | Audio Length | RTF | RAM (`TOTAL PSS`) |
|---|---|---|---|---|---|---|
| **Google TTS** (System baseline) | 0 MB | — | ~400–500 ms TTFB | — | — | ~50 MB |
| **Kokoro-82M INT8** (`cpu`, 4 threads) | 109 MB (+51 MB voices) | `1957 ms` | `5828 ms` (cold `6287 ms`, TTFB `8308 ms`) | `5.50 s` | `1.059` | `~558 MB` |
| **Kokoro-82M INT8** (`nnapi`, 4 threads) | 109 MB (+51 MB voices) | `2264 ms` | `5994 ms` (cold `6004 ms`, TTFB `8508 ms`) | `5.47 s` | `1.095` | `~558 MB` |
| **Piper Thorsten Medium INT8** (`cpu`, 4 threads) | 18 MB | `1355 ms` | **`620–654 ms`** (cold `2053 ms`) | `3.10–3.25 s` | **`0.200–0.206`** | `~163 MB` |
| **Piper Thorsten Medium INT8** (`nnapi`, 4 threads) | 18 MB | `1797 ms` | Native crash | — | — | — |
| **Kokoro-82M LiteRT** (`tasks-audio` 1.4.0, `kokoro_int8_gpu_fp16.litertlm`, `CPU`) | 281 MB | **`123 ms`** | `3829 ms` (cold `4428 ms`) | `7.38 s` | **`0.519`** | `~501 MB` |
| **Kokoro-82M LiteRT** (`tasks-audio` 1.4.0, `GPU` / Tensor G5 `NPU`) | 281–298 MB | `82 ms` (NPU) | Failed (`Failed to compile model` / `Failed to allocate tensors`) | — | — | — |
| **Soniqo Kokoro `GERMAN_MARTIN`** (`audio.soniqo:speech:0.0.29`, CPU) | ~162 MB | `4831 ms` | `7134 ms` (cold `12487 ms`, TTFB `7134 ms`) | `5.20 s` | `1.372` | `~498 MB` |
| **Soniqo Kokoro `GERMAN_VICTORIA`** (`audio.soniqo:speech:0.0.29`, CPU) | ~162 MB | `6046 ms` | `7322 ms` (cold `13668 ms`, TTFB `7322 ms`) | `6.33 s` | `1.162` | `~498 MB` |
| **Soniqo Kokoro `MULTILINGUAL`** (`audio.soniqo:speech:0.0.29`, `en`, CPU) | ~162 MB+ | `6510 ms` | `12051 ms` (cold `17253 ms`, TTFB `12051 ms`) | `6.15 s` | `1.970` | `~498 MB` |
| **`ffmpegkit-maintained/kokoro-android`** (`0.1.0`) | ~300 MB (`hexgrad/Kokoro-82M`) | — | Not published on Maven Central / no GitHub Releases (uses GPL `espeak-ng` + ONNX Runtime; streaming/54 voices gated behind paid Pro) | — | — | — |
| **Supertonic 3 INT8** (`sherpa-onnx` 2.0.4, `de`, 2T, 44.1 kHz) | 139 MB | `863 ms` | **`1592–1688 ms`** (cold `2572 ms`, TTFB `1707 ms`) | `5.11 s` | **`0.312–0.350`** | `~402 MB` |
| **Supertonic 3 INT8** (`sherpa-onnx` 2.0.4, `en`, 2T, 44.1 kHz) | 139 MB | `863 ms` | **`1547 ms`** (TTFB `1561 ms`) | `4.73 s` | **`0.327–0.340`** | `~402 MB` |

### Thread Count Comparison (Piper Thorsten Medium INT8, CPU, 3 warm runs each, ~3.0–3.25 s audio)

| `numThreads` | Init | Warm Wall Time | Warm CPU Time | RTF |
|---|---|---|---|---|
| `2` | `1325 ms` | `657–676 ms` | **`1059–1152 ms`** | `0.208–0.217` |
| `4` | `1403 ms` | **`617–629 ms`** | `1636–1669 ms` | `0.194–0.204` |

`numThreads = 2` is the better efficiency sweet spot (~35% less CPU time at only ~40–50 ms higher wall latency).

---

## 2. Key Takeaways

1. **Kokoro-82M is too heavy/slow for snappy mobile Voice Assistant replies:**
   - Even with INT8 quantization on a Pixel 10 Pro XL, synthesis runs near `1.06x` real-time (`~5.8 s` for `5.5 s` audio, `~558 MB` PSS).
   - NNAPI does not accelerate Kokoro over CPU (dynamic tensor shapes fall back to CPU).
   - A full `fp32` custom German model (e.g. `kokoro-martin.onnx`, `325 MB`) would be even slower on mobile CPU.
2. **Piper VITS (`de_DE-thorsten-medium-int8`) is fast and compact:**
   - `~5x` faster than real-time (`RTF ~0.20`, `~620–654 ms` for a `3.1 s` sentence) at `~163 MB` PSS and only `18 MB` model size.
   - Unlike AICore/GenAI, `sherpa-onnx` runs entirely inside the app process and works with the screen off/locked.
   - **NNAPI caveat:** Piper VITS crashes natively on ORT's NNAPI EP; CPU (`4` threads) is stable and fast.
3. **Phonemizer / License Constraint (`sherpa-onnx >= 2.0.0`):**
   - `sherpa-onnx >= 2.0.0` removed `espeak-ng` (GPL) from its AAR (`--vits-data-dir` is ignored for VITS), requiring either `GenerationConfig.phonemeCodepoints` or a `lexicon.txt` frontend.
   - For an Apache-2.0 app, Piper VITS + a permissive German lexicon/G2P frontend (MIT/Apache-2.0) avoids GPL dependencies while keeping `~0.20` RTF.
4. **Google TTS remains the best default:**
   - `~400–500 ms` TTFB, `~50 MB` PSS, zero APK/model size overhead, and multi-language out of the box. Piper VITS (Thorsten) is the strongest candidate if an optional unified offline voice is desired later.
5. **LiteRT Kokoro-82M (`litert-community/Kokoro-82M` via MediaPipe `tasks-audio` 1.4.0):**
   - **2x faster than ONNX Kokoro on CPU:** `RTF 0.519` (`3829 ms` for `7.38 s` audio; `123 ms` init; `~501 MB` PSS) with zero GPL dependencies (`espeak-ng` is not needed).
   - **Language limitation:** Kokoro v1.0 `.litertlm` supports 9 languages (EN-US, EN-GB, ES, FR, HI, IT, JA, PT-BR, ZH), **no German** yet.
   - **Delegate caveat on Pixel 10 (`tasks-audio` 1.4.0):** `Delegate.GPU` failed to compile the graph and the Tensor G5 `.litertlm` bundle failed tensor allocation in `TtsVocoderCalculator`; `Delegate.CPU` ran cleanly.
6. **Soniqo (`audio.soniqo:speech:0.0.29`):**
   - Ships German Kokoro fine-tunes (`GERMAN_MARTIN` & `GERMAN_VICTORIA`, ~162 MB each) with a built-in 50k-word German G2P dictionary (no `espeak-ng`).
   - Requires `compileSdk = 37`, initializes in `~4.8–6.5 s`, uses `~498 MB` PSS, and runs around real-time (`RTF ~0.94–1.37` on German, `1.18–1.97` on English; ~7–12 s TTFB for a short sentence because `synthesize()` returns the full buffer).
7. **`ffmpegkit-maintained/kokoro-android`:**
   - Not yet published on Maven Central (`0.1.0` returns 404) and has no GitHub Releases; built on `espeak-ng` (GPL) + ONNX Runtime with streaming/54 voices gated behind a paid Pro tier.
8. **Supertonic 3 INT8 (`sherpa-onnx-supertonic-3-tts-int8-2026-05-11` via `sherpa-onnx` 2.0.4):**
   - **31 languages incl. German & English, 10 speakers, 44.1 kHz, zero `espeak-ng` (non-GPL).**
   - **`~3x` faster than real-time on CPU (`RTF ~0.29–0.35`):** `~1.55–1.71 s` for a ~5 s sentence, `~12.8 s` for 44.4 s German *Nordwind* (`~402 MB` PSS, `863 ms` init).
   - `numThreads = 2` matches `4` threads on wall time (`1592–1688 ms` vs `1572–1843 ms`) while cutting CPU time in half (`~3.2–3.4 s` vs `~6.2–6.7 s`).
   - **Pixel 8 Pro (`zuma`, Tensor G3) comparison (`numThreads = 2`):** still `~2.3–2.5x` faster than real-time (`RTF ~0.39–0.47`, `~421 MB` PSS, `1.2 s` init): DE short `2.27 s` (`RTF 0.445`), DE *Nordwind* `17.46 s` (`RTF 0.393`), EN short `2.11 s` (`RTF 0.446`), EN *North Wind* `15.19 s` (`RTF 0.392`).

---

## 3. Sample Audio Recordings (Public Domain)

Generated on Pixel 10 Pro XL using *The North Wind and the Sun* / *Der Nordwind und die Sonne* (Aesop's Fable, Public Domain, ~31–38 s):

| File | Language | Engine / Voice | Audio Length | Synthesis Time | RTF |
|---|---|---|---|---|---|
| [`en_north_wind_kokoro_litert.ogg`](samples/en_north_wind_kokoro_litert.ogg) | `en-US` | LiteRT Kokoro-82M (`af_heart`, CPU) | `37.1 s` | `20.79 s` | `0.559` |
| [`en_north_wind_kokoro_onnx.ogg`](samples/en_north_wind_kokoro_onnx.ogg) | `en-US` | ONNX Kokoro-82M INT8 (`sherpa-onnx`, CPU, 4T) | `26.2 s` | `32.34 s` | `1.236` |
| [`en_north_wind_google_tts.ogg`](samples/en_north_wind_google_tts.ogg) | `en-US` | Google TTS (`en-us-x-sfg-local`) | `30.9 s` | `1.56 s` | `0.051` |
| [`de_nordwind_thorsten_piper.ogg`](samples/de_nordwind_thorsten_piper.ogg) | `de-DE` | Piper VITS Thorsten Medium INT8 (`sherpa-onnx`, CPU, 2T) | `30.5 s` | `8.23 s` | `0.270` |
| [`de_nordwind_google_tts.ogg`](samples/de_nordwind_google_tts.ogg) | `de-DE` | Google TTS (`de-de-x-deb-local`) | `38.4 s` | `2.00 s` | `0.052` |
| [`de_nordwind_soniqo_martin.ogg`](samples/de_nordwind_soniqo_martin.ogg) | `de-DE` | Soniqo Kokoro `GERMAN_MARTIN` (CPU) | `45.8 s` | `48.19 s` | `1.053` |
| [`de_nordwind_soniqo_victoria.ogg`](samples/de_nordwind_soniqo_victoria.ogg) | `de-DE` | Soniqo Kokoro `GERMAN_VICTORIA` (CPU) | `52.4 s` | `49.11 s` | `0.938` |
| [`en_north_wind_soniqo.ogg`](samples/en_north_wind_soniqo.ogg) | `en-US` | Soniqo Kokoro `MULTILINGUAL` (CPU) | `41.2 s` | `48.58 s` | `1.180` |
| [`de_nordwind_supertonic3.ogg`](samples/de_nordwind_supertonic3.ogg) | `de-DE` | Supertonic 3 INT8 (`sherpa-onnx`, CPU, 2T, 44.1 kHz) | `44.4 s` | `14.02 s` | `0.316` |
| [`en_north_wind_supertonic3.ogg`](samples/en_north_wind_supertonic3.ogg) | `en-US` | Supertonic 3 INT8 (`sherpa-onnx`, CPU, 2T, 44.1 kHz) | `38.7 s` | `11.29 s` | `0.292` |

### Supertonic 3 All 10 Voices (German, 2 Threads, 44.1 kHz)

Sample phrase: *"Hallo! Das Licht im Wohnzimmer ist jetzt eingeschaltet. Möchtest du noch etwas anderes erledigen?"*

| Speaker ID | File | Audio Length | Synthesis Time | RTF |
|---|---|---|---|---|
| `sid=0` (cold init) | [`de_supertonic3_sid0.ogg`](samples/supertonic3/de_supertonic3_sid0.ogg) | `7.68 s` | `3.16 s` | `0.411` |
| `sid=1` | [`de_supertonic3_sid1.ogg`](samples/supertonic3/de_supertonic3_sid1.ogg) | `7.22 s` | `2.15 s` | `0.299` |
| `sid=2` | [`de_supertonic3_sid2.ogg`](samples/supertonic3/de_supertonic3_sid2.ogg) | `7.91 s` | `2.42 s` | `0.306` |
| `sid=3` | [`de_supertonic3_sid3.ogg`](samples/supertonic3/de_supertonic3_sid3.ogg) | `6.60 s` | `2.06 s` | `0.312` |
| `sid=4` | [`de_supertonic3_sid4.ogg`](samples/supertonic3/de_supertonic3_sid4.ogg) | `7.44 s` | `2.29 s` | `0.308` |
| `sid=5` | [`de_supertonic3_sid5.ogg`](samples/supertonic3/de_supertonic3_sid5.ogg) | `7.68 s` | `2.45 s` | `0.318` |
| `sid=6` | [`de_supertonic3_sid6.ogg`](samples/supertonic3/de_supertonic3_sid6.ogg) | `7.53 s` | `2.37 s` | `0.315` |
| `sid=7` | [`de_supertonic3_sid7.ogg`](samples/supertonic3/de_supertonic3_sid7.ogg) | `6.34 s` | `2.03 s` | `0.320` |
| `sid=8` | [`de_supertonic3_sid8.ogg`](samples/supertonic3/de_supertonic3_sid8.ogg) | `7.20 s` | `2.22 s` | `0.308` |
| `sid=9` | [`de_supertonic3_sid9.ogg`](samples/supertonic3/de_supertonic3_sid9.ogg) | `7.67 s` | `2.28 s` | `0.298` |
