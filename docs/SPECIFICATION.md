# Android Wyoming Voice Bridge — Architecture & Project Specification

**Goal:** Use a spare or dedicated Android smartphone (especially Google Pixel
6–10 and compatible Android 13+ devices) as a low-power, local **USB speech
coprocessor (STT & TTS)** for **Home Assistant** via the **Wyoming protocol**.

**Key advantage:** Saves CPU/RAM on lean Home Assistant hosts (Raspberry Pi,
mini PCs) and keeps the GPU VRAM of a separate LLM server fully available for
local speech models (e.g. Qwen).

## 1. System architecture (high level)

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ Home Assistant Host (mini PC / Raspberry Pi – HAOS)                     │
│                                                                         │
│  ┌──────────────────────┐        ┌──────────────────────────────────┐   │
│  │ Home Assistant Core  │◄──────►│ HA Add-on: android_wyoming       │   │
│  │ (Wyoming Integration │ TCP    │ - android-tools (adb daemon)     │   │
│  │  via Supervisor      │ 10300  │ - ADB watchdog & auto-provision  │   │
│  │  discovery)          │ 10200  │   (per connected phone)          │   │
│  └──────────────────────┘        │ - Wyoming load-balancing router  │   │
│                                  │   (routes sessions to idle,      │   │
│                                  │    capability-matched phones)    │   │
│                                  │ - Persistent adbkey (/data)      │   │
│                                  └────────────────┬─────────────────┘   │
└───────────────────────────────────────────────────┼─────────────────────┘
                                                    │ USB hub (ADB Forward,
                                                    │ per phone: tcp:25300+idx
                                                    │ / tcp:25200+idx)
┌───────────────────────────────────────────────────▼─────────────────────┐
│ Android Smartphone(s) (Android 13+, e.g. Pixel 6–10, airplane mode OK)  │
│                                                                         │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │ Android Wyoming Bridge App (Kotlin, minSdk 33, single APK)       │   │
│  │ - Foreground Service (foregroundServiceType="connectedDevice")   │   │
│  │ - TCP Server (127.0.0.1:10300 STT / 127.0.0.1:10200 TTS)         │   │
│  │ - Wyoming Protocol Handler (describe / info / transcribe / ...)  │   │
│  │ - Model management (checkRecognitionSupport / triggerDownload)   │   │
│  └──────────────────┬─────────────────────────────┬─────────────────┘   │
│                     │                             │                     │
│                     ▼                             ▼                     │
│  ┌────────────────────────────────┐  ┌──────────────────────────────┐   │
│  │ SpeechRecognizer API           │  │ TextToSpeech API             │   │
│  │ createOnDeviceSpeechRecognizer │  │ android.speech.tts           │   │
│  │ + EXTRA_AUDIO_SOURCE (pipe,    │  │ Neural offline voices        │   │
│  │   PCM 16 kHz, segmented)       │  │                              │   │
│  └────────────────────────────────┘  └──────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────┘
```

With **multiple phones** (issue #25) the add-on provisions every connected
device and the Wyoming router load-balances: `describe` responses are
aggregated (deduplicated language/voice union), and each `transcribe` /
`synthesize` session is routed to an idle phone supporting the requested
language/voice, with brief queuing and failover. Home Assistant still sees a
single STT and TTS provider.

## 2. Hardware compatibility (Pixel 6 through 10 & other Android devices)

A **single signed APK (`arm64-v8a`, `minSdk = 33`)** covers all listed
generations without code changes.

| Feature | Pixel 6 / 6 Pro | Pixel 7 / 7 Pro | Pixel 8 / 8a / 8 Pro | Pixel 9 / 9 Pro | Pixel 10 / 10 Pro |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SoC / chip** | Tensor G1 | Tensor G2 | Tensor G3 | Tensor G4 | Tensor G5 |
| **RAM** | 8 / 12 GB | 8 / 12 GB | 8 / 12 GB | 12 / 16 GB | 12 / 16 GB |
| **API (`EXTRA_AUDIO_SOURCE`)** | Yes (since Android 13) | Yes | Yes | Yes | Yes |
| **Offline STT (`SpeechRecognizer`)** | Yes (standard) | Yes (standard) | Yes (standard) | Yes (standard) | Yes (standard) |
| **Offline TTS (`TextToSpeech`)** | Yes (neural) | Yes (neural) | Yes (neural) | Yes (neural) | Yes (neural) |
| **Gemini Nano (AICore)** | No | No | Yes (text) | Yes (multimodal) | Yes (multimodal v3) |
| **80 % charge limit / bypass** | Limited / no | Limited | **Yes (native)** | **Yes (native)** | **Yes (native)** |
| **Expected STT latency (3–4 s)** | ~500–800 ms | ~400–650 ms | ~250–450 ms | ~200–350 ms | ~150–250 ms |
| **Expected TTS latency** | ~400–600 ms | ~300–500 ms | ~200–350 ms | ~180–300 ms | ~150–250 ms |
| **Idle power draw (airplane mode)** | ~0.5–1.0 W | ~0.4–0.8 W | ~0.2–0.5 W | ~0.2–0.5 W | ~0.2–0.4 W |

* **Important:** The public system API `SpeechRecognizer` does **not** use
  Gemini Nano; it uses the local offline language packs of the *Google Speech
  Services*. A Pixel 8 (or 8a) is the price/performance sweet spot thanks to
  charging bypass and low latency.
* **Optional post-processing:** Via the *Google AI Edge SDK* / *ML Kit GenAI
  APIs*, Gemini Nano (on Pixel 8–10 as well as supported Samsung, Xiaomi and
  OnePlus devices) can optionally be enabled through an `isAvailable()` check.

## 3. Android app specification (`android-app/`)

### 3.1 Manifest & permissions

* `minSdk = 33` (Android 13), `targetSdk = 36` (Android 16)
* `android.permission.FOREGROUND_SERVICE`
* `android.permission.FOREGROUND_SERVICE_CONNECTED_DEVICE`
* `android.permission.CHANGE_NETWORK_STATE` (required companion permission for
  the `connectedDevice` foreground service type on Android 14+)
* `android.permission.INTERNET` (for local loopback sockets and optional model downloads)
* Service declaration: `android:foregroundServiceType="connectedDevice"` (avoids
  the strict Android 14+ background restrictions for `microphone`, because
  audio is injected over TCP via `EXTRA_AUDIO_SOURCE` instead of the mic).

### 3.2 Standby / lockscreen behaviour

* **Lockscreen behaviour:** After the first unlock following a reboot (*After
  First Unlock*), `SpeechRecognizer` and `TextToSpeech` keep working reliably
  with the display off and locked.
* **Doze mode / battery optimization:** The add-on automatically whitelists
  the app during provisioning:
  ```bash
  adb shell dumpsys deviceidle whitelist +dev.local.wyomingbridge
  ```
* **Recommended device settings:** Screen lock set to *None* (for fully
  automatic phone reboots) and enable the 80 % charge limit.

### 3.3 Speech model management (STT & TTS)

* **STT (`SpeechRecognizer`):**
  * Query installed, pending and available languages via
    `checkRecognitionSupport(intent, executor, callback)`
    (`installedOnDeviceLanguages`, `pendingOnDeviceLanguages`,
    `supportedOnDeviceLanguages`).
  * Background download of missing packs (while internet is available) via
    `triggerModelDownload(intent, executor, modelDownloadListener)` including
    progress reporting (0–100 %).
* **TTS (`TextToSpeech`):**
  * Query offline-available voices via `tts.voices` filtered by
    `voice.isNetworkConnectionRequired == false`.
  * Install missing voices by invoking the system intent
    `TextToSpeech.Engine.ACTION_INSTALL_TTS_DATA` (one-time confirmation on
    the phone display required).

### 3.4 Audio injection (important implementation detail)

`RecognizerIntent.EXTRA_AUDIO_SOURCE` expects a **`ParcelFileDescriptor`**
pointing to an already-open audio source — not a boolean flag. The app feeds
the network audio like this:

1. Create a pipe with `ParcelFileDescriptor.createPipe()`.
2. Put the read end into `EXTRA_AUDIO_SOURCE`, plus
   `EXTRA_AUDIO_SOURCE_SAMPLING_RATE = 16000`,
   `EXTRA_AUDIO_SOURCE_CHANNEL_COUNT = 1`,
   `EXTRA_AUDIO_SOURCE_ENCODING = AudioFormat.ENCODING_PCM_16BIT`.
3. Set `EXTRA_SEGMENTED_SESSION = EXTRA_AUDIO_SOURCE` so the recognition
   session survives pauses and ends **only when the audio pipe is closed**
   (i.e. on the Wyoming `audio-stop` event).
4. Write incoming `audio-chunk` payloads to the pipe's write end.
5. Collect results from `onResults` / `onSegmentResults` and answer the
   Wyoming `transcribe` request with a `transcript` event.

`SpeechRecognizer` must be created and used on the main thread; all TCP I/O
runs on background threads and is marshalled via a `Handler`.

## 4. Home Assistant add-on (`android_wyoming/`)

A **Supervisor add-on** is significantly more robust than a HACS integration,
because `usb: true`, `udev: true` and the official `android-tools` `adb`
binary guarantee reliable USB multiplexing and reconnects.

### 4.1 Repository structure (monorepo)

```text
ha-android-wyoming-addon/
├── LICENSE                         # Apache License 2.0
├── NOTICE                          # Notes on android-tools, AndroidX, ...
├── repository.yaml                 # Metadata for the HA add-on store
├── README.md                       # Docs + "My Home Assistant" 1-click button
├── docs/
│   └── SPECIFICATION.md            # This document
├── .github/
│   └── workflows/
│       └── builder.yaml            # Multi-arch build (aarch64 + amd64) -> ghcr.io
├── android-app/                    # Kotlin project (produces bridge.apk)
└── android_wyoming/                # The actual Home Assistant add-on
    ├── config.yaml
    ├── Dockerfile
    ├── run.sh                      # Multi-device ADB watchdog
    ├── wyoming-router.py           # Wyoming load-balancing router (issue #25)
    ├── status-server.py            # Ingress status page (per-device cards)
    ├── tests/                      # Python unit tests (router + status page)
    ├── DOCS.md
    ├── icon.png                    # 128x128 px
    └── logo.png                    # 250x100 px
```

### 4.2 Persistence & behaviour across Home Assistant restarts

* **Persistent ADB keys:** `run.sh` / `Dockerfile` must set
  `export HOME=/data` and `export ANDROID_SDK_HOME=/data` so that `adbkey`
  and `adbkey.pub` live in the persistent `/data` volume.
* **One-time pairing:** After confirming *"Always allow from this computer"*
  on the phone, the trust survives Home Assistant restarts and add-on updates
  without further user action.
* **Recommended developer options:** Disable *"Reset USB debugging
  authorization"* (revoke authorizations after inactivity) and set *Default
  USB configuration* to *File transfer*.

### 4.3 Example `repository.yaml`

```yaml
name: Android Wyoming Voice Bridge Add-on Repository
url: https://github.com/<your-user>/ha-android-wyoming-addon
maintainer: André Düwel
```

### 4.4 Example `android_wyoming/config.yaml`

```yaml
name: "Android Wyoming Voice Bridge"
description: "Use an Android smartphone (e.g. Pixel 6–10) as a local STT & TTS coprocessor over USB/ADB via the Wyoming protocol."
version: "1.0.0"
slug: "android_wyoming"
image: "ghcr.io/<your-user>/android-wyoming"
arch:
  - aarch64
  - amd64
startup: services
boot: auto
usb: true
udev: true
discovery:
  - wyoming
ports:
  10300/tcp: 10300
  10200/tcp: 10200
options:
  default_language: "de-DE"
  auto_install_apk: true
schema:
  default_language: str
  auto_install_apk: bool
```

### 4.5 `run.sh` watchdog flow (multi-device)

1. Set environment variables (`HOME=/data`, `ANDROID_SDK_HOME=/data`).
2. `adb start-server` and wait until `adb devices` reports at least one phone
   in state `device` (handle `unauthorized`/`offline` states with clear log
   messages).
3. Start the **Wyoming router** (`wyoming-router.py`) on `0.0.0.0:10300`
   (STT) / `:10200` (TTS) and the Ingress status page.
4. Reconcile the device set with `adb devices` (every few seconds):
   - **New phone:** assign stable per-device forward ports from
     `/data/wyoming_ports.json` (STT `25300+idx`, TTS `25200+idx`), install
     the APK (`adb -s <serial> install -r /app/bridge.apk`), whitelist from
     Doze (`dumpsys deviceidle whitelist`), create the forwardings
     (`adb -s <serial> forward tcp:253xx tcp:10300` etc.) and start the
     foreground service:
     ```bash
     adb -s <serial> shell am start-foreground-service \
       -n dev.local.wyomingbridge/.BridgeService
     ```
   - **Vanished phone:** drop it from the registry; other phones keep running.
   - **Existing phone with lost forwardings:** restore them.
5. Write the live device registry (`/tmp/wyoming_devices.json`: serial, model,
   per-device STT/TTS ports) consumed by the router; the router probes each
   phone's `describe` to learn its languages/voices and mirrors busy/health
   state to `/tmp/wyoming_router_state.json` for the status page.
6. The router answers `describe` with the deduplicated union of all healthy
   phones' capabilities and routes `transcribe` / `synthesize` to an idle,
   capability-matched phone (queuing + failover, see issue #25).
7. Send Supervisor discovery for **both** aggregated endpoints (two discovery
   messages, one per port):
   ```bash
   bashio::discovery "wyoming" "$(bashio::var.json uri "tcp://$(hostname):10300")"
   bashio::discovery "wyoming" "$(bashio::var.json uri "tcp://$(hostname):10200")"
   ```
   Home Assistant then shows two discovered "Wyoming Protocol" entries (STT
   and TTS); both are confirmed once and survive add-on restarts.

> **Multi-phone hardware note:** use a **powered USB hub** so the host's USB
> port is not overloaded while several phones charge and provision.

## 5. Distribution & updates

* **Pre-built images:** A GitHub Action builds ready `amd64` and `aarch64`
  images on every Git tag and pushes them to **`ghcr.io`**, then publishes a
  multi-arch manifest.
* **1-click installation:** Users add the repository via a *"My Home
  Assistant"* badge in the `README.md`.
* **Updates:** Increasing `version` in `config.yaml` plus a new release
  triggers the regular add-on update in Home Assistant automatically.

## 6. Licensing model

* **Main license:** **Apache License 2.0** (as `LICENSE` in the repository
  root).
  * 100 % compatible with **Home Assistant Core**, the **Home Assistant
    Companion for Android** and **AOSP**.
  * Contains an explicit patent clause and disclaimer (sensible for
    ADB/USB provisioning).
* **Third-party notices:** A `NOTICE` file cleanly lists the dependencies used
  (`android-tools` / Apache 2.0, AndroidX libraries, the Wyoming protocol
  reference implementation).