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
# - Optionally exposes the adb server (5037) for remote debugging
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
# Internal adb-forward ports: adb forward binds to loopback only, so the
# public endpoints are socat proxies on 0.0.0.0 forwarding to these.
readonly STT_FWD=25300
readonly TTS_FWD=25200
# Ingress status page (see config.yaml ingress_port).
readonly STATUS_PORT=9000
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
    local out rc
    out="$(adb install -r "${APK_PATH}" 2>&1)"
    rc=$?
    # Signature mismatch (e.g. the phone has a build signed with a different
    # debug keystore than the one bundled here). -r cannot replace across
    # signatures, so drop the old package and install fresh. This wipes the
    # app data (voice packs, settings); a stable committed debug keystore
    # keeps routine updates signature-compatible so this rarely triggers.
    if [[ ${rc} -ne 0 ]] && grep -q "INSTALL_FAILED_UPDATE_INCOMPATIBLE" <<<"${out}"; then
        bashio::log.warning "Signature mismatch - reinstalling ${PACKAGE} from scratch"
        adb uninstall "${PACKAGE}" >/dev/null 2>&1
        out="$(adb install "${APK_PATH}" 2>&1)"
        rc=$?
    fi
    if [[ ${rc} -eq 0 ]]; then
        bashio::log.info "Bridge APK installed"
    else
        bashio::log.error "APK installation failed: ${out}"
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
    # adb shell drops empty arguments, so only pass the language extra when
    # the option actually has a value (the app falls back to its default).
    local lang
    lang="$(bashio::config 'default_language' || true)"
    local lang_args=()
    if [[ -n "${lang}" ]]; then
        lang_args=(--es language "${lang}")
    fi
    adb shell am start-foreground-service \
        -n "${SERVICE}" \
        --ei stt_port "${STT_PORT}" \
        --ei tts_port "${TTS_PORT}" \
        "${lang_args[@]}" \
        || bashio::log.error "Could not start ${SERVICE}"
}

# ------------------------------------------------------------------------------
# (Re-)create the adb port forwardings.
# ------------------------------------------------------------------------------
setup_forwards() {
    bashio::log.info "Setting up adb port forwardings"
    adb forward "tcp:${STT_FWD}" "tcp:${STT_PORT}" \
        || bashio::log.error "Forward for STT port ${STT_PORT} failed"
    adb forward "tcp:${TTS_FWD}" "tcp:${TTS_PORT}" \
        || bashio::log.error "Forward for TTS port ${TTS_PORT} failed"
    start_proxies
}

# ------------------------------------------------------------------------------
# Expose the loopback-only adb forwards on all interfaces so Home Assistant
# can reach the endpoints (the add-on container has its own network namespace).
# ------------------------------------------------------------------------------
stt_proxy_pid=""
tts_proxy_pid=""

start_proxies() {
    # base-debian has no procps, so track the proxy PIDs ourselves.
    [[ -n "${stt_proxy_pid}" ]] && kill "${stt_proxy_pid}" 2>/dev/null
    [[ -n "${tts_proxy_pid}" ]] && kill "${tts_proxy_pid}" 2>/dev/null
    socat "TCP-LISTEN:${STT_PORT},fork,bind=0.0.0.0" "TCP:127.0.0.1:${STT_FWD}" &
    stt_proxy_pid=$!
    socat "TCP-LISTEN:${TTS_PORT},fork,bind=0.0.0.0" "TCP:127.0.0.1:${TTS_FWD}" &
    tts_proxy_pid=$!
    bashio::log.info "Endpoint proxies listening on 0.0.0.0:${STT_PORT} and :${TTS_PORT}"
}

proxies_alive() {
    [[ -n "${stt_proxy_pid}" ]] && kill -0 "${stt_proxy_pid}" 2>/dev/null || return 1
    [[ -n "${tts_proxy_pid}" ]] && kill -0 "${tts_proxy_pid}" 2>/dev/null || return 1
    return 0
}

# ------------------------------------------------------------------------------
# Ingress status page: a tiny python server that mirrors the app's status screen
# (detected device, STT languages, TTS voices). Started once and kept alive by
# the watchdog loop below.
# ------------------------------------------------------------------------------
status_pid=""

start_status_server() {
    [[ -n "${status_pid}" ]] && kill "${status_pid}" 2>/dev/null
    python3 /status-server.py "${STATUS_PORT}" &
    status_pid=$!
    bashio::log.info "Status page listening on 0.0.0.0:${STATUS_PORT} (Ingress)"
}

status_alive() {
    [[ -n "${status_pid}" ]] && kill -0 "${status_pid}" 2>/dev/null
}

# ------------------------------------------------------------------------------
# Start the adb server. With expose_adb_port the server must listen on all
# interfaces (adb -a) so a development host can reach the phone with
# `adb -H <ha-host> -P 5037` even when the phone runs in airplane mode at the
# HA machine. A socat proxy is not an option here: the adb server already
# holds 127.0.0.1:5037, so 0.0.0.0:5037 cannot be bound next to it.
# ------------------------------------------------------------------------------
start_adb_server() {
    if bashio::config.true 'expose_adb_port'; then
        adb -a start-server || bashio::log.error "Could not start adb server (all interfaces)"
    else
        adb start-server || bashio::log.error "Could not start adb server"
    fi
}

# True when the adb server is reachable on the external interface, i.e. it
# was started with -a. Used to recover after an adb server restart dropped
# the all-interfaces binding.
adb_server_external() {
    local ip
    ip="$(hostname -i 2>/dev/null | awk '{print $1}')"
    [[ -z "${ip}" ]] && return 1
    (exec 3<>/dev/tcp/"${ip}"/5037) 2>/dev/null
}

# ------------------------------------------------------------------------------
# Wait until both endpoints answer a Wyoming describe request, then announce
# them to Home Assistant via Supervisor discovery (one message per endpoint).
# A plain TCP connect is not enough: the adb forward listener accepts even
# when the bridge service on the phone is down, so probe with a real describe
# frame and require an info response.
# ------------------------------------------------------------------------------
wait_for_endpoints() {
    local port
    for port in "${STT_PORT}" "${TTS_PORT}"; do
        bashio::log.info "Waiting for endpoint on port ${port}"
        local attempts=0
        until printf '{ "type": "describe" }\n' \
            | nc -w 2 "localhost" "${port}" 2>/dev/null | grep -q '"type"'; do
            sleep 1
            attempts=$((attempts + 1))
            if (( attempts > 120 )); then
                bashio::log.warning "Endpoint on port ${port} not answering after 120s"
                break
            fi
        done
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
start_adb_server
start_status_server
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
    if ! adb forward --list | grep -q "tcp:${STT_FWD}" \
        || ! adb forward --list | grep -q "tcp:${TTS_FWD}"; then
        bashio::log.info "Port forwardings missing - restoring"
        setup_forwards
    fi

    # Proxy died?
    if ! proxies_alive; then
        bashio::log.info "Endpoint proxies missing - restarting"
        start_proxies
    fi

    # Status page died?
    if ! status_alive; then
        bashio::log.info "Status page missing - restarting"
        start_status_server
    fi

    # adb server lost its all-interfaces binding (e.g. restarted by an
    # adb command without -a)? Restore it when exposure is enabled.
    if bashio::config.true 'expose_adb_port' && ! adb_server_external; then
        bashio::log.info "ADB server not listening on all interfaces - restarting with -a"
        adb kill-server >/dev/null 2>&1
        start_adb_server
    fi
done