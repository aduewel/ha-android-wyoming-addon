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
