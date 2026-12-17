# Device Compatibility & Performance

Tested Android devices running **Android Wyoming Voice Bridge** (`arm64-v8a`, Android 13+ / minSdk 33).

## Verified Devices

| Device | Android | SoC / RAM | STT (Soda) | TTS (Offline) | Notes |
| --- | --- | --- | --- | --- | --- |
| **Google Pixel 8 Pro** | 17 | Tensor G3 / 12 GB | Working | Working (`24 kHz` neural) | Reference device; runs in airplane mode over USB/ADB |

## Reporting Your Device

We are very interested in compatibility and performance feedback across different Android phones and tablets (especially older Pixels, Samsung, Xiaomi, OnePlus, etc.).

Please open an issue or PR adding your device to the table above with:
- Device model and Android version
- Installed Google Speech Services / TTS engine version
- Observed STT recognition latency and TTS synthesis speed
- Any quirks (e.g. Doze / battery optimization, USB reconnect behavior, missing offline language packs)
