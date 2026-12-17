# Android Wyoming Voice Bridge

This add-on turns an Android smartphone (Google Pixel 6–10 and other
Android 13+ devices) into a fully local **speech coprocessor (STT & TTS)**
for Home Assistant via the Wyoming protocol, connected over USB.

## How it works

- The add-on runs `adb` (Android platform tools) and keeps a persistent
  connection to the phone.
- The bundled **bridge APK** runs a foreground service on the phone that
  exposes two Wyoming TCP endpoints:
  - STT (speech-to-text) on port **10300**, using the on-device
    `SpeechRecognizer` with injected audio (the phone microphone is not used).
  - TTS (text-to-speech) on port **10200**, using offline neural voices.
- `adb forward` maps both phone ports into the add-on, and Supervisor
  discovery announces them to Home Assistant.

## Prerequisites

1. Android phone with Android 13 or newer.
2. *Developer options* enabled (tap *Build number* seven times in *About
   phone*).
3. *USB debugging* enabled, *Default USB configuration* set to *File
   transfer*.
4. Recommended: disable *"Reset USB debugging authorization"* in developer
   options and set the screen lock to *None*.

## Status page

The add-on exposes a live **status page** through Home Assistant Ingress
(open the add-on and use the *Voice Bridge Status* panel). It mirrors the
status screen of the Android app and shows:

- the **detected Android device** (manufacturer, model, Android version),
- whether the **STT and TTS endpoints** are up,
- the **on-device speech-to-text languages** installed on the phone,
- the **offline text-to-speech voices** grouped per language.

The page refreshes every few seconds and works even while no phone is
connected (it then shows "No device connected"), so you can use it to check
the USB connection and provisioning state.

## Setup

1. Connect the phone via USB to the Home Assistant host.
2. Confirm the *"Allow USB debugging?"* dialog on the phone and tick
   **"Always allow from this computer"**.
3. Start the add-on. The log shows the provisioning steps:
   - APK installation (unless `auto_install_apk` is disabled)
   - Doze whitelist
   - Port forwardings and service start
4. After the endpoints answer, two discovered **Wyoming Protocol** entries
   appear under *Settings → Devices & services*. Confirm both.
5. Use them in your Assist pipeline as the STT and TTS providers.

## Configuration

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `default_language` | string | `de-DE` | Preferred STT/TTS language passed to the app |
| `auto_install_apk` | bool | `true` | Install/update the bridge APK on the phone |
| `expose_adb_port` | bool | `false` | Also expose the ADB server on port 5037 |

## Notes

- **Speech models:** the first STT/TTS use may require downloading offline
  language packs on the phone (Google Speech Services / Google TTS). You can
  trigger downloads from the app UI on the phone while it has internet
  access, or let the app download them in the background.
- **Persistence:** ADB keys live in `/data`, so the phone pairing survives
  add-on restarts and updates.
- **Ports:** 10300 (STT) and 10200 (TTS) are forwarded via `adb forward`
  and are also exposed by the add-on for direct access.

## Troubleshooting

- **"Phone is unauthorized"** — open the phone screen and accept the USB
  debugging dialog; disable USB debugging authorization reset if it keeps
  reappearing.
- **No discovered entries** — check the add-on log for
  "Sent discovery for tcp://..." lines; restart the add-on afterwards.
- **STT/TTS entities missing** — confirm the discovered integrations and
  make sure the offline language packs are installed on the phone.