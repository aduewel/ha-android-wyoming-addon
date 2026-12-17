# TODO

Open items for the Android Wyoming voice bridge. Done items are tracked in
the git history; this list only holds what is still missing.

## Voice quality

- [ ] **More natural speech output (TTS)**: replace/augment the robotic
      Google TTS offline voices with **Kokoro-82M**, run fully on-device:
  - Runtimes to evaluate: **ONNX Runtime Mobile**, **Sherpa-ONNX** (ships
    Kokoro support incl. streaming), **LiteRT** (ex-TFLite) with NNAPI/XNNPACK.
  - Target the Pixel **NPU** where available (LiteRT NNAPI delegation or
    Sherpa-ONNX NNAPI backend); fall back to CPU/XNNPACK otherwise.
  - Budget: ~82 M params → ~160–330 MB per voice pack depending on
    precision (fp32 vs int8); int8 quantized is the realistic target.
  - Integrate as an alternative TTS backend behind the existing Wyoming
    TTS server (the handler already abstracts the synthesis engine), with
    voice packs managed like the STT language packs (install UI + progress).
  - Keep `TextToSpeech` as fallback backend so the bridge works on devices
    without a usable NPU or when the Kokoro pack is not installed.
- [ ] Optional: listen through the current Google voices and maintain a
      manual label map (gender/timbre) for the most common locales, on top
      of the auto-generated `VoiceNaming` descriptions.

## Add-on packaging

- [x] Ship the APK inside the add-on image (`android_wyoming/`): CI builds
      the APK and places it as `bridge.apk` into the build context; the
      watchdog installs/updates it on the phone. Verified with a local
      `docker run --privileged` smoke test against a real Pixel: device
      detect → APK install → foreground service → adb forwards → Wyoming
      describe answers on both endpoints, healthcheck green.
- [x] Multi-arch GHCR build: `ghcr.io/aduewel/android-wyoming:dev` carries
      an amd64+arm64 manifest (HA builder matrix in CI).
- [x] Live end-to-end test against HA 2026.12.2: both Wyoming config
      entries load (`stt.android_wyoming_voice_bridge_stt`,
      `tts.android_wyoming_voice_bridge_tts`), `tts.speak` synthesizes
      through the phone (WAV played on a voice satellite), and STT
      transcribes edge-tts speech and real dialogue (Marshals S02E02)
      correctly. Fixed along the way: `satellite` must be an object not a
      list, voices need `attribution`, each endpoint advertises only its
      own program, and empty final `onResults` fall back to the last
      partial.
- [x] Optional ADB exposure (`expose_adb_port`, default off): the adb
      server runs with `-a` so a dev host can reach the phone with
      `adb -H <ha-host> -P 5037` while the phone runs in airplane mode at
      the HA machine. Verified: remote `adb devices` + `shell getprop`.

## App / robustness

- [x] Handle TTS engine re-init after connectivity changes (airplane mode
      toggling transiently fails synthesis with `-4` until the engine is
      re-bound).
- [ ] **In-app performance & resource statistics**: track and expose STT/TTS
      processing times, streaming delays, and app CPU/RAM usage (e.g. on the
      Android status screen and the add-on Ingress `/status.json` page) to
      make cross-device benchmarking easy.

## Testing / CI

- [ ] **Hardware E2E smoke tests (STT & TTS)** on a self-hosted runner
      attached to a test Pixel (or parallel install on the same phone):
  - Add a Gradle test flavor/buildType with `applicationIdSuffix ".dev"` and
    separate Wyoming ports (e.g. `11300`/`11200` via `BuildConfig`) so the
    test APK can run alongside the production bridge without overwriting it
    (only avoid running concurrent STT sessions against Soda).
  - Assert structural invariants instead of bit-exact audio diffs:
    - **TTS:** `audio-start` (`24000 Hz`, 16-bit mono), `0` duplicate
      `audio-chunk` payloads, non-silent peak amplitude.
    - **STT:** stream a known 16 kHz German/English clip and verify a single
      final `transcript` arrives only after `audio-stop` with expected
      keywords.
  - Security: because the repo is public, run the self-hosted runner only on
    `push` to `main` (with `paths:` filter on `android-app/**` and
    `android_wyoming/**`), never on untrusted `pull_request` events.