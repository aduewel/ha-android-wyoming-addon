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

- [ ] Ship the APK inside the add-on image (`android_wyoming/`): copy
      `bridge.apk` into the Docker image and install it on first start via
      the adb side-channel.
- [ ] Multi-arch GHCR build (the image itself is arch-independent; the APK
      is arm64-v8a only) and publish via the existing CI.
- [ ] Live end-to-end test of the HA Assist pipeline (STT → intent → TTS)
      against the add-on, including the Wyoming discovery.

## App / robustness

- [ ] Investigate the device microphone returning digital silence
      (peak = 0) on the Pixel 8 Pro; irrelevant for the audio-injection
      path used by the add-on, but needed if the mic is ever used directly.
- [ ] Handle TTS engine re-init after connectivity changes (airplane mode
      toggling transiently fails synthesis with `-4` until the engine is
      re-bound).