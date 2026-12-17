# Findings: On-Device STT Post-Processing with ML Kit GenAI Proofreading (Gemini Nano / AICore)

Related issue: [#26](https://github.com/aduewel/ha-android-wyoming-addon/issues/26)

## Setup Evaluated
- **Dependency:** `com.google.mlkit:genai-proofreading:1.0.0-beta1` (`ProofreaderOptions.InputType.VOICE`, `Language.GERMAN` / `Language.ENGLISH`)
- **Devices tested:**
  - **Google Pixel 10 Pro XL** (`mustang` / `laguna`, Android 17, `com.google.android.aicore` installed)
  - **Google Pixel 8 Pro** (`husky` / `zuma`, Android 17, `com.google.android.aicore` installed)
- **Audio test material:** 16 kHz mono 16-bit PCM dialogue clips (`de-DE` and `en-US`) extracted from `Marshals` S02E09 with subtitle text as reference, streamed at 1x real-time over Wyoming `transcribe` (`2048` B / `64 ms` chunks, `250 ms` leading + `1000 ms` trailing silence).

---

## 1. Quality & Latency (Pixel 10 Pro XL, Unlocked + Foreground)

| Clip | Reference (Subtitles) | Raw Soda STT | Gemini Nano Proofreading | GenAI Latency |
|---|---|---|---|---|
| `sent1_de` (`de-DE`) | *Seine Sicherheit zu koordinieren hatte für uns seinen Preis, aber morgen fliegt er nach Montana und wir sind ihn für immer los.* | `Sicherheit zu koordinieren hatte für uns einen Preis aber morgen fliegt er nach Montana und wir sind ihn für immer los nein` | `Wir hatten einen Preis, um die Sicherheit zu koordinieren, aber morgen fliegt er nach Montana und wir sind ihn für immer los, nein.` | `1574 ms` |
| `sent2_de` (`de-DE`) | *Die Pferde haben sich nach dem Umzug aus Texas wohl eingewöhnt.* | `die Pferde haben sich nach dem Umzug aus Texas wohl eingewöhnt ja` | `Die Pferde haben sich nach dem Umzug aus Texas wohl eingewöhnt, ja.` | `953 ms` |
| `sent1_en` (`en-US`) | *... but he's on a plane to Montana tomorrow and out of our lives.* | `Price but he's on a plane of Montana tomorrow and out of our lives` | `Price, but he is on a plane to Montana tomorrow and out of our lives.` | `858 ms` |

### Observations
- **Punctuation & capitalization:** Raw Soda output lacks sentence-initial capitalization and punctuation; Gemini Nano reliably adds periods, commas, and capitalization.
- **Contextual error correction:** On `sent1_en`, Gemini Nano corrected Soda's misrecognition `"plane of Montana"` → `"plane to Montana"`.
- **Rewriting risk:** On `sent1_de`, Proofreading slightly rewrote the opening clause (*"Sicherheit zu koordinieren hatte für uns einen Preis..."* → *"Wir hatten einen Preis, um die Sicherheit zu koordinieren..."*). For short smart-home commands, raw Soda is preferable; GenAI mainly helps longer dictation.
- **Latency overhead:** `~850–1600 ms` added on top of Soda finalization.

---

## 2. Device & Lifecycle Constraints (AICore)

| Device | `mWakefulness` | `isKeyguardShowing` | `MainActivity` Foreground | Result |
|---|---|---|---|---|
| **Pixel 10 Pro XL** | `Awake` | `false` (unlocked) | **Yes** | **Works** (`858–1574 ms`) |
| **Pixel 10 Pro XL** | `Awake` | `false` (unlocked) | **No** (`KEYCODE_HOME`) | **Fails** (`2-INFERENCE_ERROR / statusCode=30` in `62–97 ms`) |
| **Pixel 10 Pro XL** | `Awake` (`KEYCODE_WAKEUP`) | `true` (locked) | Yes | **Fails** (`2-INFERENCE_ERROR / statusCode=30` in `160 ms`) |
| **Pixel 10 Pro XL** | `Dreaming` / `Dozing` | `true` (locked) | Yes / No | **Fails** (`2-INFERENCE_ERROR / statusCode=30` in `138–283 ms`) |
| **Pixel 8 Pro** | `Awake` | `false` (unlocked) | Yes | **Fails** (`3-PREPARATION_ERROR / 606-FEATURE_NOT_FOUND`: Feature `617` DE / `614` EN) |

### Implications for `ha-android-wyoming-addon`
1. **Not suitable as a headless default:** AICore enforces both an **unlocked device** (`isKeyguardShowing=false`) and a **visible foreground Activity** (`MainActivity`), and `genai-proofreading` is not available on Pixel 8 Pro (`606-FEATURE_NOT_FOUND`).
2. **Optional feature only:** If added in the future, it should be an opt-in toggle (default `false`) with a bounded timeout and automatic fallback to the raw Soda transcript, aimed at dedicated always-on/unlocked Pixel 9/10+ setups.
3. **Bug discovered during evaluation:** `SttHandler.onError()` did not return early when `finalResultSent` was already `true`, which could emit a spurious `error` event after `onResults()` had already accepted a transcript. Fixed in `SttHandler.kt`.

---

## 3. License-Free Audio Fixtures for Automated STT Tests
For reproducible CI/local STT regression tests without copyrighted media:
- **Mozilla Common Voice (`CC0`):** Real human speech with exact reference transcripts in `de-DE`, `en-US`, etc. (`~50–150 KB` per short sentence).
- **Thorsten-Voice / HUI-Audio-Corpus (`CC0`, German) & LibriSpeech (`Public Domain` / `CC-BY 4.0`, English):** Clean single-sentence recordings with exact transcripts.
