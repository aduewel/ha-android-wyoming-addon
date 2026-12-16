#!/command/with-contenv bashio
# vim: ft=bash
# shellcheck shell=bash
# ==============================================================================
# Android Wyoming Voice Bridge - add-on watchdog
#
# - Waits for the Android phone over USB (ADB)
# - Installs/updates the bridge APK (optional)
# - Whitelists the app from Doze battery optimization
# - Sets up adb port forwardings (STT 10300, TTS 10200)
# - Starts the bridge foreground service on the phone
# - Sends Wyoming discovery to Home Assistant (one message per endpoint)
# - Re-establishes everything automatically on USB reconnects
# ==============================================================================

set -u

readonly PACKAGE="dev.local.wyomingbridge"
readonly SERVICE="${PACKAGE}/.BridgeService"
readonly APK_PATH="/app/bridge.apk"
readonly STT_PORT=10300
readonly TTS_PORT=10200
readonly CHECK_INTERVAL=5

# ADB keys (adbkey/adbkey.pub) live in the persistent /data volume.
export HOME=/data
export ANDROID_SDK_HOME=/data
mkdir -p /data

bashio::log.info "Starting Android Wyoming Voice Bridge watchdog"

# ------------------------------------------------------------------------------
# Wait until adb reports the phone with status "device".
# ------------------------------------------------------------------------------
wait_for_device() {
    local state
    while true; do
        state="$(adb devices | awk 'NR>1 && NF>=2 {print $2}' | head -n 1)"
        case "${state}" in
            device)
                bashio::log.info "Android device connected"
                return 0
                ;;
            unauthorized)
                bashio::log.warning "Phone is unauthorized - confirm 'Always allow from this computer' on the phone display"
                ;;
            offline)
                bashio::log.warning "Phone is offline - retrying"
                ;;
            "")
                bashio::log.warning "No Android device found - connect the phone via USB"
                ;;
            *)
                bashio::log.warning "Unexpected device state: ${state}"
                ;;
        esac
        sleep 5
    done
}

# ------------------------------------------------------------------------------
# Install or update the bridge APK when auto_install_apk is enabled.
# ------------------------------------------------------------------------------
install_apk() {
    if ! bashio::config.true 'auto_install_apk'; then
        bashio::log.info "auto_install_apk disabled - skipping APK installation"
        return 0
    fi
    if [[ ! -f "${APK_PATH}" ]]; then
        bashio::log.warning "No APK found at ${APK_PATH} - skipping installation"
        return 0
    fi
    bashio::log.info "Installing bridge APK on the phone"
    if adb install -r "${APK_PATH}"; then
        bashio::log.info "Bridge APK installed"
    else
        bashio::log.error "APK installation failed"
        return 1
    fi
}

# ------------------------------------------------------------------------------
# Keep the app alive: Doze whitelist + foreground service start.
# ------------------------------------------------------------------------------
provision_device() {
    bashio::log.info "Whitelisting ${PACKAGE} from Doze battery optimization"
    adb shell dumpsys deviceidle whitelist "+${PACKAGE}" || true

    bashio::log.info "Starting bridge foreground service"
    adb shell am start-foreground-service \
        -n "${SERVICE}" \
        --ei stt_port "${STT_PORT}" \
        --ei tts_port "${TTS_PORT}" \
        --es language "$(bashio::config 'default_language')" \
        || bashio::log.error "Could not start ${SERVICE}"
}

# ------------------------------------------------------------------------------
# (Re-)create the adb port forwardings.
# ------------------------------------------------------------------------------
setup_forwards() {
    bashio::log.info "Setting up adb port forwardings"
    adb forward "tcp:${STT_PORT}" "tcp:${STT_PORT}" \
        || bashio::log.error "Forward for STT port ${STT_PORT} failed"
    adb forward "tcp:${TTS_PORT}" "tcp:${TTS_PORT}" \
        || bashio::log.error "Forward for TTS port ${TTS_PORT} failed"
}

# ------------------------------------------------------------------------------
# Wait until both endpoints answer a Wyoming describe request, then announce
# them to Home Assistant via Supervisor discovery (one message per endpoint).
# ------------------------------------------------------------------------------
wait_for_endpoints() {
    local port
    for port in "${STT_PORT}" "${TTS_PORT}"; do
        bashio::log.info "Waiting for endpoint on port ${port}"
        local attempts=0
        until (exec 3<>"/dev/tcp/localhost/${port}") 2>/dev/null; do
            sleep 1
            attempts=$((attempts + 1))
            if (( attempts > 120 )); then
                bashio::log.warning "Endpoint on port ${port} not reachable after 120s"
                break
            fi
        done
        exec 3>&- 2>/dev/null || true
        exec 3<&- 2>/dev/null || true
    done
}

send_discovery() {
    local host
    host="$(hostname)"
    local port
    for port in "${STT_PORT}" "${TTS_PORT}"; do
        local config
        config="$(bashio::var.json uri "tcp://${host}:${port}")"
        if bashio::discovery "wyoming" "${config}" > /dev/null; then
            bashio::log.info "Sent discovery for tcp://${host}:${port}"
        else
            bashio::log.error "Discovery for tcp://${host}:${port} failed"
        fi
    done
}

# ------------------------------------------------------------------------------
# Main loop
# ------------------------------------------------------------------------------
adb start-server || bashio::log.error "Could not start adb server"
wait_for_device
install_apk || true
provision_device
setup_forwards
wait_for_endpoints
send_discovery

while true; do
    sleep "${CHECK_INTERVAL}"

    # Phone disappeared or was reconnected?
    state="$(adb devices | awk 'NR>1 && NF>=2 {print $2}' | head -n 1)"
    if [[ "${state}" != "device" ]]; then
        bashio::log.warning "Device state changed to '${state:-none}' - waiting for reconnect"
        wait_for_device
        install_apk || true
        provision_device
        setup_forwards
        wait_for_endpoints
        send_discovery
        continue
    fi

    # Forwarding lost (e.g. after adb server restart)?
    if ! adb forward --list | grep -q "tcp:${STT_PORT}" \
        || ! adb forward --list | grep -q "tcp:${TTS_PORT}"; then
        bashio::log.info "Port forwardings missing - restoring"
        setup_forwards
    fi
done