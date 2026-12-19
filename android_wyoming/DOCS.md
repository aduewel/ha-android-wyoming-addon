# Android Wyoming Voice Bridge

This add-on turns an Android smartphone (Google Pixel 6–10 and other
Android 13+ devices) into a fully local **speech coprocessor (STT & TTS)**
for Home Assistant via the Wyoming protocol, connected over USB.

## How it works

- The add-on runs `adb` (Android platform tools) and keeps a persistent
  connection to **one or more** phones connected via USB.
- The bundled **bridge APK** runs a foreground service on each phone that
  exposes two Wyoming TCP endpoints:
  - STT (speech-to-text) on port **10300**, using the on-device
    `SpeechRecognizer` with injected audio (the phone microphone is not used).
  - TTS (text-to-speech) on port **10200**, using offline neural voices.
- `adb forward` maps both phone ports into the add-on **per device**
  (STT `25300+idx`, TTS `25200+idx`).
- A **Wyoming load-balancing router** serves the aggregated endpoints on
  `0.0.0.0:10300` / `:10200` and routes every session to an idle,
  capability-matched phone. Supervisor discovery announces the aggregated
  endpoints to Home Assistant — HA still sees exactly one STT and one TTS
  provider no matter how many phones are attached.

## Multiple phones

All USB-connected phones are provisioned automatically and used in parallel:

- Sessions are routed to a phone that **supports the requested language/voice**
  and is currently **idle**; concurrent requests from multiple satellites run
  on different phones.
- If every matching phone is busy, sessions queue briefly (up to 60 s); if a
  phone becomes unreachable, the router fails over to the next eligible one.
- Hot-plug works: connect or disconnect phones at any time without disturbing
  the other active phones.
- Use a **powered USB hub** for multi-phone setups so the host's USB port is
  not overloaded while the phones charge.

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
(open the add-on and use the *Voice Bridge Status* panel). It shows **one card
per connected phone** with:

- manufacturer, model, Android version and serial,
- whether that phone's **STT and TTS endpoints** are up,
- the phone's **busy/idle state** and active session count,
- the **on-device speech-to-text languages** installed on that phone,
- the **offline text-to-speech voices** grouped per language.

Each card has a **Benchmark** button (TTS + STT loopback across all installed
languages for that phone); the overview card runs the benchmark across **all
connected devices**. The page refreshes every few seconds and works even while
no phone is connected (it then shows "No device connected"), so you can use it
to check the USB connection and provisioning state.

## Setup

1. Connect the phone(s) via USB to the Home Assistant host (use a powered USB
   hub for more than one phone).
2. Confirm the *"Allow USB debugging?"* dialog on each phone and tick
   **"Always allow from this computer"**.
3. Start the add-on. The log shows the provisioning steps per phone:
   - APK installation (unless `auto_install_apk` is disabled)
   - Doze whitelist
   - Port forwardings and service start
4. After the router reports a ready device, two discovered **Wyoming Protocol**
   entries appear under *Settings → Devices & services*. Confirm both.
5. Use them in your Assist pipeline as the STT and TTS providers.

## Configuration

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `default_language` | string | `de-DE` | Preferred STT/TTS language passed to the app |
| `auto_install_apk` | bool | `true` | Install/update the bridge APK on the phone |
| `expose_adb_port` | bool | `false` | Also expose the ADB server on port 5037 |

Supertonic 3 INT8 (~122 MB, cached in `/data`) is downloaded and provisioned
automatically in the background over ADB. Each phone runs a one-time real-time
self-test; Supertonic voices (`supertonic-de-DE-s0..s9`, `supertonic-en-US-s0..s9`)
only appear in Home Assistant once **`RTF < 1.0`** passes. Progress and any
errors/warnings are shown on the Status page along with a **Retry Supertonic**
button (re-running the Benchmark also re-evaluates Supertonic 3).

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