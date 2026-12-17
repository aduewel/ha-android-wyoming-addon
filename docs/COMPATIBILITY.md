# Device Compatibility & Performance

Tested Android devices running **Android Wyoming Voice Bridge** (`arm64-v8a`, Android 13+ / minSdk 33).

## Verified Devices

| Device | Android | SoC / RAM | STT (Soda) | TTS (Offline) | Notes |
| --- | --- | --- | --- | --- | --- |
| **Google Pixel 10 Pro XL** | 17 | `laguna` (Tensor G5) / 15.2 GB | Working (`de-DE` 1517 ms, `en-US` 780 ms) | Working (`24000 Hz`, avg 628 ms, 0 dups) | Google TTS `googletts.google-speech-apk_20261109.02_p0.1017739697`; avg TTFB 603 ms; App RAM 23.5 MB; airplane mode over USB/ADB |
| **Google Pixel 8 Pro** | 17 | `zuma` (Tensor G3) / 11.3 GB | Working (`de-DE` 1525 ms, `en-US` 1530 ms) | Working (`24000 Hz`, avg 782 ms, 0 dups) | Google TTS `googletts.google-speech-apk_20261109.02_p0.1017739697`; avg TTFB 750 ms; App RAM 49.7 MB; airplane mode over USB/ADB |

## Reporting Your Device

We are very interested in compatibility and performance feedback across different Android phones and tablets (especially older Pixels, Samsung, Xiaomi, OnePlus, etc.).

The easiest way to measure your device is the **Run Benchmark** button on the add-on's Ingress status page (*Voice Bridge Status*), which generates a ready-to-paste Markdown row and a pre-filled **Submit to GitHub** link.

Please open an issue or PR adding your device to the table above with:
- Device model and Android version
- Installed Google Speech Services / TTS engine version
- Observed STT recognition latency and TTS synthesis speed
- Any quirks (e.g. Doze / battery optimization, USB reconnect behavior, missing offline language packs)
