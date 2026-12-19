# Android Wyoming Voice Bridge

[![Build](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/builder.yaml/badge.svg)](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/builder.yaml)
[![Tests](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/tests.yaml/badge.svg)](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/tests.yaml)
[![Lint](https://img.shields.io/badge/Lint-ShellCheck%20%2B%20Android%20Lint-informational)](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/tests.yaml)
[![Coverage](https://img.shields.io/badge/Coverage-JaCoCo%20%2B%20coverage.py-informational)](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/tests.yaml)
[![CodeQL](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/codeql.yaml/badge.svg)](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/codeql.yaml)
[![Dependency Review](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/dependency-review.yaml/badge.svg)](https://github.com/aduewel/ha-android-wyoming-addon/actions/workflows/dependency-review.yaml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

Turn a spare Android phone (Pixel 6–10 and other Android 13+ devices) into a
low-power, fully local **speech coprocessor (STT & TTS)** for Home Assistant
via the [Wyoming protocol](https://github.com/OHF-Voice/wyoming) — connected
over USB.

**Why?** Give that drawer-bound smartphone a second life as a whisper-quiet,
zero-subscription AI voice engine! Instead of bogging down your Raspberry Pi or
keeping a power-hungry GPU server humming 24/7, you offload STT & TTS to
purpose-built mobile silicon—freeing CPU, RAM, and VRAM for Home Assistant and
your other local services. Best of all, a phone idling in airplane mode with the
screen off draws just **~1–2 W** (**~9–18 kWh/year**), delivering fast,
always-on local voice for roughly **$1.50–$3** (or **€3–€6**) **a year** in
electricity—a fraction of the $20–$70+ / €40–€150+ a dedicated server burns.

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Faduewel%2Fha-android-wyoming-addon)

## How it works

```mermaid
flowchart LR
    HA["Home Assistant\n(Assist / Wyoming)"]

    subgraph Addon["Supervisor Add-on (android_wyoming)"]
        Router["Wyoming Router\n10300 (STT) · 10200 (TTS)\nload-balances across phones"]
        Watchdog["ADB Watchdog & Status\n(run.sh · Ingress :9000)"]
    end

    subgraph Phones["Android Phones (USB / ADB)"]
        STT1["Phone 1\nWyoming STT/TTS"]
        STT2["Phone 2\nWyoming STT/TTS"]
        STTN["Phone N\nWyoming STT/TTS"]
    end

    HA <-->|"TCP 10300 / 10200"| Router
    Router <-->|"adb forward (per device)"| STT1
    Router <-->|"adb forward (per device)"| STT2
    Router <-->|"adb forward (per device)"| STTN
    Watchdog -.->|"Provisioning & Keepalive"| Phones
```

- The **add-on** keeps the USB connection alive (persistent ADB keys in
  `/data`, auto-reconnect, APK install, Doze whitelist) and advertises the
  phones to Home Assistant via Supervisor discovery.
- A **Wyoming load-balancing router** replaces the old per-port proxies:
  Home Assistant sees one STT and one TTS endpoint, while each session is
  routed to an idle, capability-matched phone (language/voice aware, with
  brief queuing and failover). Multiple phones therefore run in parallel.
- The **Android app** runs a foreground service with two Wyoming TCP servers.
  Audio is injected into the on-device speech recognizer through
  `RecognizerIntent.EXTRA_AUDIO_SOURCE` (a pipe), so the phone's microphone is
  not used at all.
- Everything runs locally: no cloud, no API keys.

<p align="center">
  <img src="docs/images/app-status.png" alt="Wyoming Bridge Android App" width="360" />
</p>

## Repository layout

| Path | Description |
| --- | --- |
| `android-app/` | Kotlin app (single APK, `arm64-v8a`, minSdk 33) |
| `android_wyoming/` | Home Assistant Supervisor add-on |
| `docs/COMPATIBILITY.md` | Tested devices & performance feedback |
| `docs/SPECIFICATION.md` | Architecture & project specification |
| `.github/workflows/builder.yaml` | Multi-arch image build (amd64 + aarch64) → GHCR |

> **Device feedback welcome:** We are very interested in real-world STT/TTS performance on different Android devices. See [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md) to share your results.

## Installation

1. Add this repository as an add-on repository in Home Assistant
   (Settings → Apps → ⋮ → Repositories, or use the badge above).
2. Install **Android Wyoming Voice Bridge**.
3. Connect the Android phone via USB, enable *Developer options* → *USB
   debugging*, and confirm *"Always allow from this computer"* when prompted.
4. Start the add-on. It installs the bridge APK on the phone, sets up port
   forwardings and sends discovery to Home Assistant.
5. Two discovered integrations appear (one for STT, one for TTS) — confirm
   both under *Settings → Devices & services*, then use them in your Assist
   voice pipeline.

### Multiple phones

The add-on supports **several phones at the same time** (issue #25). Every
connected phone is provisioned automatically (APK install, Doze whitelist,
service start, port forwarding) and the Wyoming router load-balances across
them:

- Each session (`transcribe` / `synthesize`) is routed to an **idle phone that
  supports the requested language/voice**; concurrent requests from multiple
  satellites run in parallel on different phones.
- If all matching phones are busy, sessions queue briefly; if a phone drops,
  the router fails over to the next eligible one.
- Phones can be hot-plugged at any time — existing sessions on the other
  phones are not disrupted.
- The Ingress status page shows one card per phone (model, serial, busy/idle,
  languages/voices) and the benchmark can run per device or across all
  devices.

> **Powered USB hub recommended:** phones charge while attached. With two or
> more phones, use a **powered (externally supplied) USB hub** so the HA
> host's USB port is not overloaded (a typical host port supplies ~0.9–1.5 A,
> a phone in boot/provisioning mode can draw more).

### Installing offline STT & TTS language packs

Because everything runs locally (and the phone can stay in airplane mode), you
need to download the offline speech packs on the phone once while it has
internet access:

- **STT (Speech-to-text):** Open the **Wyoming Bridge** app on the phone and
  tap **Install language packs** (or go to *Android Settings → System →
  Languages → Speech → On-device speech recognition*).
- **TTS (Text-to-speech):** Tap **Install / manage voices** in the app (or go
  to *Android Settings → Accessibility / System → Text-to-speech output →
  Google Speech Recognition & Synthesis → Install voice data*).

### Recommended phone settings

- Battery: enable the 80 % charge limit where available (Pixel 8+)
- The add-on whitelists the app from Doze automatically.

## Configuration

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `default_language` | string | `de-DE` | Preferred STT/TTS language |
| `auto_install_apk` | bool | `true` | Install/update the bridge APK on the phone automatically |
| `expose_adb_port` | bool | `false` | Also expose the ADB server on port 5037 (see below) |

### Automatic Supertonic 3 TTS & expression tags

The add-on automatically downloads (~122 MB, cached in `/data`) and provisions
the Apache-2.0 **Supertonic 3 INT8** model over ADB in the background (so it
does not delay Google STT/TTS startup and works with the phone in airplane
mode).

After installation, each phone runs a one-time **on-device real-time self-test**
(`RTF = synthesis time / audio duration`). Only if the phone is faster than
real-time (**`RTF < 1.0`**) are the 20 voices (`supertonic-de-DE-s0..s9`,
`supertonic-en-US-s0..s9`) advertised in Home Assistant. While downloading,
installing, benchmarking, or if a phone is too slow / fails, the voices stay
hidden in Home Assistant and the **Status page** shows a live info/warning
banner with a **Retry Supertonic** button (re-running the compatibility
benchmark also re-evaluates Supertonic 3).

Supertonic 3 supports 10 inline paralinguistic expression tags (best placed at
the start or end of a sentence):

`<laugh>`, `<sigh>`, `<breath>`, `<surprise>`, `<scream>`, `<throatclear>`,
`<sad>`, `<angry>`, `<cough>`, `<yawn>`

If your Assist LLM prompt emits any of these tags, the Android app
automatically strips all 10 tags (including accidental closing tags like
`</laugh>`) before falling back to Google TTS voices so they are never spoken
literally and do not interfere with Google TTS output. Closing tags are also
stripped before Supertonic 3 synthesis.

Example Assist system prompt snippet:

```text
For natural speech synthesis (Supertonic TTS), you may sparingly insert only
these exact standalone inline tags (preferably at the start or end of a
sentence) where emotionally fitting: <laugh>, <sigh>, <breath>, <surprise>,
<scream>, <throatclear>, <sad>, <angry>, <cough>, <yawn>.
These are standalone tokens, NOT XML/HTML pairs: NEVER output closing tags
like </laugh> or </sigh>, and do not invent any other tags, stage directions,
or markdown.
```

### Airplane mode and ADB access

The phone can run in airplane mode attached to the HA machine: the Wyoming
endpoints work over USB/ADB regardless. If you still need ADB access to the
phone from a development host (e.g. for logcat or app debugging), enable
`expose_adb_port`. The add-on then proxies the container's ADB server to
port 5037, and you can reach the phone with:

```bash
adb -H <ha-host> -P 5037 devices
```

Note that the add-on's ADB server owns the USB connection in this setup —
a local ADB server on the development host cannot see the phone at the same
time. The exposed server has no authentication of its own beyond the Android
USB authorization dialog, so only enable it on trusted networks.

### Phone not detected?

A phone with **USB debugging disabled** still enumerates on USB (MTP/charge
mode) but never appears in `adb devices`. Since 1.3.0 the add-on detects any
phone-like USB device (MTP/ADB interface, USB strings, or known Android
vendor) and reports it:

- **Add-on log:** `USB: <model>: USB debugging appears to be OFF - enable it
  under Settings > System > Developer options > USB debugging` (or
  `...connected but not authorized - confirm the 'Allow USB debugging?'
  prompt on the phone`).
- **Ingress status page:** a "USB devices without ADB" warning card.

Checklist when a phone is missing: enable USB debugging, set the USB mode to
file transfer, confirm the "Allow USB debugging?" dialog (tick *Always
allow*), and use a data-capable USB cable (charge-only cables are a common
trap). For multiple phones use a powered USB hub.

## Building from source

```bash
# Android app (requires JDK 17+, Android SDK 36)
cd android-app && ./gradlew assembleRelease

# Add-on image (requires Docker)
docker build -t android-wyoming local:dev android_wyoming/
```

CI builds multi-arch images to `ghcr.io` on every release
(see `.github/workflows/builder.yaml`).

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).