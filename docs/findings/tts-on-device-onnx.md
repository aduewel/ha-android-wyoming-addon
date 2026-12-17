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
