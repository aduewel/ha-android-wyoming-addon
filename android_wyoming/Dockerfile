# syntax=docker/dockerfile:1
# Base image: multi-arch (amd64 + aarch64), kept in sync by Renovate in CI.
ARG BUILD_FROM=ghcr.io/home-assistant/base-debian:trixie-2026.11.1
FROM ${BUILD_FROM}

# adb (Android Debug Bridge client), netcat for the health check and python3
# for the Wyoming router + Ingress status page.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        adb \
        netcat-openbsd \
        python3 \
    && rm -rf /var/lib/apt/lists/*

# Bridge APK: built by CI from android-app/ (see .github/workflows/builder.yaml).
# For local builds, place a previously built APK here as bridge.apk.
COPY bridge.apk /app/bridge.apk
COPY run.sh /run.sh
COPY status-server.py /status-server.py
COPY wyoming-router.py /wyoming-router.py
COPY usb_hint.py /usb_hint.py
RUN chmod a+x /run.sh /status-server.py /wyoming-router.py

# Keep ADB keys and SDK state in the persistent /data volume so that the
# phone pairing survives add-on restarts and updates.
ENV HOME=/data \
    ANDROID_SDK_HOME=/data

HEALTHCHECK --start-period=5m --start-interval=10s --interval=60s \
    CMD printf '{ "type": "describe" }\n' | nc -w 2 localhost 10300 | grep -q '"type"' \
        || exit 1

LABEL \
    org.opencontainers.image.title="Home Assistant App: Android Wyoming Voice Bridge" \
    org.opencontainers.image.description="Local STT & TTS coprocessor on an Android phone via USB/ADB" \
    org.opencontainers.image.source="https://github.com/aduewel/ha-android-wyoming-addon" \
    org.opencontainers.image.licenses="Apache License 2.0"

CMD [ "/run.sh" ]