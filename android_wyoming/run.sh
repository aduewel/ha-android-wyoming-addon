#!/command/with-contenv bashio
# vim: ft=bash
# shellcheck shell=bash
# ==============================================================================
# Android Wyoming Voice Bridge - add-on watchdog (multi-device)
#
# - Waits for Android phones over USB (ADB) and enumerates ALL connected
#   devices (multi-phone support, see issue #25)
# - Installs/updates the bridge APK on every phone (optional)
# - Whitelists the app from Doze battery optimization per phone
# - Assigns stable per-device internal forward ports (STT 25300+idx,
#   TTS 25200+idx) recorded in /data/wyoming_ports.json
# - Maintains a live device registry (/tmp/wyoming_devices.json) consumed by
#   the Wyoming load-balancing router
# - Runs the Wyoming router on 0.0.0.0:10300 (STT) / :10200 (TTS), replacing
#   the former socat proxies: one aggregated endpoint for Home Assistant that
#   routes each session to an idle, capability-matched phone
# - Optionally exposes the adb server (5037) for remote debugging
# - Sends Wyoming discovery to Home Assistant (one message per endpoint)
# - Handles USB hot-plug per device without disrupting other devices
# ==============================================================================

set -u

readonly PACKAGE="dev.local.wyomingbridge"
readonly SERVICE="${PACKAGE}/.BridgeService"
readonly APK_PATH="/app/bridge.apk"
readonly STT_PORT=10300
readonly TTS_PORT=10200
# Internal adb-forward port bases: adb forward binds to loopback only, so the
# public endpoints are served by the Wyoming router on 0.0.0.0. Each device
# gets its own forward pair (25300+idx / 25200+idx), assigned stably per
# serial and persisted in /data.
readonly STT_FWD_BASE=25300
readonly TTS_FWD_BASE=25200
# Ingress status page (see config.yaml ingress_port).
readonly STATUS_PORT=9000
readonly CHECK_INTERVAL=5
# Live device registry read by wyoming-router.py (atomic writes).
readonly DEVICE_REGISTRY="/tmp/wyoming_devices.json"
# Stable serial -> forward-port mapping (persistent across restarts).
readonly PORT_MAP="/data/wyoming_ports.json"

# ADB keys (adbkey/adbkey.pub) live in the persistent /data volume.
export HOME=/data
export ANDROID_SDK_HOME=/data
mkdir -p /data

# Known devices: serial -> "stt_port tts_port", plus model for the registry.
declare -A DEV_STT=()
declare -A DEV_TTS=()
declare -A DEV_MODEL=()

bashio::log.info "Starting Android Wyoming Voice Bridge watchdog (multi-device)"

# ------------------------------------------------------------------------------
# Serials currently in "device" state, one per line.
# ------------------------------------------------------------------------------
adb_serials() {
    adb devices | awk 'NR>1 && $2=="device" {print $1}'
}

# ------------------------------------------------------------------------------
# USB-level hint: a phone with USB debugging disabled still enumerates on USB
# (MTP/charge mode) but never appears in `adb devices`. usb_hint.py scans
# sysfs for known Android vendors and reports why a connected phone is not
# usable. Logged only when the hint set changes, to keep the log clean.
# ------------------------------------------------------------------------------
last_usb_hint="__init__"

check_usb_hints() {
    local summary
    summary="$(python3 /usb_hint.py --summary 2>/dev/null || true)"
    if [[ "${summary}" == "${last_usb_hint}" ]]; then
        return 0
    fi
    last_usb_hint="${summary}"
    if [[ -n "${summary}" ]]; then
        while IFS= read -r line; do
            bashio::log.warning "USB: ${line}"
        done <<<"${summary}"
    fi
}

# ------------------------------------------------------------------------------
# Wait until adb reports at least one phone with status "device".
# ------------------------------------------------------------------------------
wait_for_device() {
    while true; do
        if [[ -n "$(adb_serials)" ]]; then
            bashio::log.info "Android device(s) connected"
            return 0
        fi
        check_usb_hints
        local states
        states="$(adb devices | awk 'NR>1 && NF>=2 {print $2}' | sort | uniq -c | tr '\n' ';')"
        if [[ -n "${states}" ]]; then
            bashio::log.warning "No phone in 'device' state yet (${states}) - unauthorized/offline?"
        else
            bashio::log.warning "No Android device found - connect a phone via USB"
        fi
        sleep 5
    done
}

# ------------------------------------------------------------------------------
# Assign (or reuse) the stable internal forward ports for one serial.
# Prints "<stt_port> <tts_port>".
# ------------------------------------------------------------------------------
assign_ports() {
    local serial="$1"
    python3 - "${PORT_MAP}" "${STT_FWD_BASE}" "${TTS_FWD_BASE}" "${serial}" <<'PYEOF'
import json, os, sys
path, stt_base, tts_base, serial = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
try:
    with open(path, "r", encoding="utf-8") as f:
        mapping = json.load(f)
except (OSError, ValueError):
    mapping = {}
if serial not in mapping:
    used = {v.get("stt") for v in mapping.values()}
    idx = 0
    while stt_base + idx in used:
        idx += 1
    mapping[serial] = {"stt": stt_base + idx, "tts": tts_base + idx}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(mapping, f)
    os.replace(tmp, path)
entry = mapping[serial]
print(entry["stt"], entry["tts"])
PYEOF
}

# ------------------------------------------------------------------------------
# Install or update the bridge APK on one device when auto_install_apk is set.
# ------------------------------------------------------------------------------
apk_version_on_device() {
    local serial="$1"
    adb -s "${serial}" shell dumpsys package "${PACKAGE}" 2>/dev/null | awk '
        /versionCode=/ && !vc { for (i=1;i<=NF;i++) if ($i ~ /^versionCode=/) { split($i,a,"="); vc=a[2] } }
        /versionName=/ && !vn { split($0,a,"versionName="); vn=a[2]; sub(/[[:space:]].*$/, "", vn) }
        END { if (vn != "" || vc != "") printf "%s (%s)", (vn ? vn : "?"), (vc ? vc : "?") }
    '
}

install_apk() {
    local serial="$1"
    if ! bashio::config.true 'auto_install_apk'; then
        local cur
        cur="$(apk_version_on_device "${serial}")"
        bashio::log.info "auto_install_apk disabled - skipping APK installation on ${serial} (installed: ${cur:-unknown})"
        return 0
    fi
    if [[ ! -f "${APK_PATH}" ]]; then
        bashio::log.warning "No APK found at ${APK_PATH} - skipping installation"
        return 0
    fi
    bashio::log.info "Installing bridge APK on ${serial}"
    local out rc
    out="$(adb -s "${serial}" install -r "${APK_PATH}" 2>&1)"
    rc=$?
    # Signature mismatch (e.g. the phone has a build signed with a different
    # debug keystore than the one bundled here). -r cannot replace across
    # signatures, so drop the old package and install fresh. This wipes the
    # app data (voice packs, settings); a stable committed debug keystore
    # keeps routine updates signature-compatible so this rarely triggers.
    if [[ ${rc} -ne 0 ]] && grep -q "INSTALL_FAILED_UPDATE_INCOMPATIBLE" <<<"${out}"; then
        bashio::log.warning "Signature mismatch - reinstalling ${PACKAGE} on ${serial} from scratch"
        adb -s "${serial}" uninstall "${PACKAGE}" >/dev/null 2>&1
        out="$(adb -s "${serial}" install "${APK_PATH}" 2>&1)"
        rc=$?
    fi
    if [[ ${rc} -eq 0 ]]; then
        local cur
        cur="$(apk_version_on_device "${serial}")"
        bashio::log.info "Bridge APK installed on ${serial} (version: ${cur:-unknown})"
    else
        bashio::log.error "APK installation failed on ${serial}: ${out}"
        return 1
    fi
}

start_bridge() {
    local serial="$1"
    bashio::log.info "Starting bridge foreground service on ${serial}"
    # adb shell drops empty arguments, so only pass the language extra when
    # the option actually has a value (the app falls back to its default).
    local lang
    lang="$(bashio::config 'default_language' || true)"
    local lang_args=()
    if [[ -n "${lang}" ]]; then
        lang_args=(--es language "${lang}")
    fi
    adb -s "${serial}" shell am start-foreground-service \
        -n "${SERVICE}" \
        --ei stt_port "${STT_PORT}" \
        --ei tts_port "${TTS_PORT}" \
        "${lang_args[@]}" \
        || bashio::log.error "Could not start ${SERVICE} on ${serial}"
}

bridge_alive() {
    local serial="$1"
    adb -s "${serial}" shell pidof "${PACKAGE}" >/dev/null 2>&1
}

# ------------------------------------------------------------------------------
# Keep the app alive on one device: Doze whitelist + foreground service start.
# ------------------------------------------------------------------------------
provision_device() {
    local serial="$1"
    bashio::log.info "Whitelisting ${PACKAGE} from Doze battery optimization on ${serial}"
    adb -s "${serial}" shell dumpsys deviceidle whitelist "+${PACKAGE}" || true
    start_bridge "${serial}"
}

# ------------------------------------------------------------------------------
# (Re-)create the adb port forwardings for one device.
# ------------------------------------------------------------------------------
setup_forwards() {
    local serial="$1" stt="$2" tts="$3"
    bashio::log.info "Setting up adb port forwardings for ${serial} (stt ${stt} / tts ${tts})"
    adb -s "${serial}" forward "tcp:${stt}" "tcp:${STT_PORT}" >/dev/null \
        || bashio::log.error "Forward for STT port ${STT_PORT} failed on ${serial}"
    adb -s "${serial}" forward "tcp:${tts}" "tcp:${TTS_PORT}" >/dev/null \
        || bashio::log.error "Forward for TTS port ${TTS_PORT} failed on ${serial}"
}

# ------------------------------------------------------------------------------
# Write the live device registry consumed by wyoming-router.py.
# ------------------------------------------------------------------------------
write_registry() {
    local tmp="${DEVICE_REGISTRY}.tmp"
    {
        for serial in "${!DEV_STT[@]}"; do
            printf '%s|%s|%s|%s\n' \
                "${serial}" "${DEV_MODEL[$serial]:-?}" "${DEV_STT[$serial]}" "${DEV_TTS[$serial]}"
        done
    } | python3 -c '
import json, sys
devices = []
for line in sys.stdin:
    line = line.rstrip("\n")
    if not line:
        continue
    serial, model, stt, tts = line.split("|")
    devices.append({"serial": serial, "model": model, "stt_port": int(stt), "tts_port": int(tts)})
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump({"devices": devices}, f)
' "${tmp}"
    mv "${tmp}" "${DEVICE_REGISTRY}"
}

# ------------------------------------------------------------------------------
# Automatic background Supertonic 3 INT8 TTS model provisioning (~122 MB,
# cached in /data). Runs asynchronously so Google STT/TTS starts immediately.
# ------------------------------------------------------------------------------
SUPERTONIC_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2"
SUPERTONIC_ARCHIVE="/data/supertonic-3.tar.bz2"
SUPERTONIC_STATUS_FILE="/tmp/supertonic_status.json"
SUPERTONIC_LOCK_DIR="/tmp/supertonic_sync.lock"

write_supertonic_status() {
    local state="$1"
    local message="$2"
    local tmp="${SUPERTONIC_STATUS_FILE}.tmp"
    if python3 -c '
import json, sys, time
state, message, path = sys.argv[1], sys.argv[2], sys.argv[3]
with open(path, "w") as f:
    json.dump({"state": state, "message": message, "updated_at": int(time.time())}, f)
' "${state}" "${message}" "${tmp}" 2>/dev/null; then
        mv "${tmp}" "${SUPERTONIC_STATUS_FILE}" || true
    fi
}

sync_supertonic() (
    local serial="$1"
    if ! mkdir "${SUPERTONIC_LOCK_DIR}" 2>/dev/null; then
        return 0
    fi
    trap 'rmdir "${SUPERTONIC_LOCK_DIR}" 2>/dev/null || true' EXIT

    if [[ ! -s "${SUPERTONIC_ARCHIVE}" ]]; then
        write_supertonic_status "downloading" "Downloading Supertonic 3 INT8 model (~122 MB)..."
        bashio::log.info "Downloading Supertonic 3 INT8 model (~122 MB) into /data"
        if ! python3 -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])" \
            "${SUPERTONIC_URL}" "${SUPERTONIC_ARCHIVE}.tmp"; then
            rm -f "${SUPERTONIC_ARCHIVE}.tmp"
            write_supertonic_status "error" "Failed to download Supertonic 3 model — will retry on next device sync"
            bashio::log.error "Failed to download Supertonic 3 model"
            return 1
        fi
        mv "${SUPERTONIC_ARCHIVE}.tmp" "${SUPERTONIC_ARCHIVE}"
    fi
    if ! adb -s "${serial}" shell "run-as ${PACKAGE} test -f files/supertonic/duration_predictor.int8.onnx" >/dev/null 2>&1; then
        write_supertonic_status "installing" "Installing Supertonic 3 model on ${serial}..."
        bashio::log.info "Installing Supertonic 3 model on ${serial}"
        if ! { adb -s "${serial}" push "${SUPERTONIC_ARCHIVE}" /data/local/tmp/supertonic.tar.bz2 >/dev/null \
            && adb -s "${serial}" shell "run-as ${PACKAGE} sh -c 'mkdir -p files/supertonic && tar -xjf /data/local/tmp/supertonic.tar.bz2 -C files/supertonic --strip-components=1'"; }; then
            write_supertonic_status "error" "Failed to extract Supertonic 3 model on ${serial}"
            bashio::log.error "Failed to extract Supertonic 3 model on ${serial}"
            adb -s "${serial}" shell rm -f /data/local/tmp/supertonic.tar.bz2 >/dev/null 2>&1 || true
            return 1
        fi
        adb -s "${serial}" shell rm -f /data/local/tmp/supertonic.tar.bz2 >/dev/null 2>&1 || true
    fi
    write_supertonic_status "installed" "Supertonic 3 model installed — waiting for on-device real-time self-test"
)

# ------------------------------------------------------------------------------
# Reconcile the known device set with `adb devices`:
# - new device: assign ports, install APK, forward, start service
# - vanished device: drop from the registry (other devices keep running)
# - existing device with lost forwards: restore them
# ------------------------------------------------------------------------------
sync_devices() {
    local current serial stt tts
    current="$(adb_serials)"

    for serial in ${current}; do
        if [[ -z "${DEV_STT[$serial]:-}" ]]; then
            bashio::log.info "New Android device detected: ${serial}"
            read -r stt tts <<<"$(assign_ports "${serial}")"
            DEV_STT[$serial]="${stt}"
            DEV_TTS[$serial]="${tts}"
            DEV_MODEL[$serial]="$(adb -s "${serial}" shell getprop ro.product.model 2>/dev/null | tr -d '\r')"
            install_apk "${serial}" || true
            setup_forwards "${serial}" "${stt}" "${tts}"
            provision_device "${serial}"
            sync_supertonic "${serial}" &
        else
            # Forwardings lost (e.g. after adb server restart)?
            if ! adb forward --list | grep -q "^${serial}[[:space:]].*tcp:${DEV_STT[$serial]}" \
                || ! adb forward --list | grep -q "^${serial}[[:space:]].*tcp:${DEV_TTS[$serial]}"; then
                bashio::log.info "Port forwardings missing for ${serial} - restoring"
                setup_forwards "${serial}" "${DEV_STT[$serial]}" "${DEV_TTS[$serial]}"
            fi
            # Bridge app process died or failed initial start?
            if ! bridge_alive "${serial}"; then
                bashio::log.warning "Bridge process missing on ${serial} - restarting service"
                start_bridge "${serial}"
            fi
        fi
    done

    for serial in "${!DEV_STT[@]}"; do
        if ! grep -qx "${serial}" <<<"${current}"; then
            bashio::log.info "Device ${serial} disconnected"
            unset "DEV_STT[${serial}]" "DEV_TTS[${serial}]" "DEV_MODEL[${serial}]"
        fi
    done

    write_registry
}

# ------------------------------------------------------------------------------
# Wyoming load-balancing router: replaces the former socat proxies. Serves the
# aggregated STT (:10300) / TTS (:10200) endpoints for Home Assistant and
# routes each session to an idle, capability-matched phone.
# ------------------------------------------------------------------------------
router_pid=""

start_router() {
    [[ -n "${router_pid}" ]] && kill "${router_pid}" 2>/dev/null
    python3 /wyoming-router.py &
    router_pid=$!
    bashio::log.info "Wyoming router listening on 0.0.0.0:${STT_PORT} and :${TTS_PORT}"
}

router_alive() {
    [[ -n "${router_pid}" ]] && kill -0 "${router_pid}" 2>/dev/null
}

# ------------------------------------------------------------------------------
# Ingress status page: a tiny python server that mirrors the app's status screen
# (per-device info, STT languages, TTS voices). Started once and kept alive by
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
# Wait until the router answers a Wyoming describe request with at least one
# healthy device (aggregated asr/tts capabilities). A plain TCP connect is not
# enough: the router answers even while no phone is provisioned, so probe with
# a real describe frame and require non-empty capabilities.
# ------------------------------------------------------------------------------
wait_for_endpoints() {
    bashio::log.info "Waiting for the Wyoming router to report a ready device"
    local attempts=0
    until printf '{ "type": "describe" }\n' \
        | nc -w 2 localhost "${STT_PORT}" 2>/dev/null | grep -q '"languages"'; do
        sleep 1
        attempts=$((attempts + 1))
        if (( attempts > 120 )); then
            bashio::log.warning "Router reported no ready device after 120s"
            break
        fi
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
# Main
# ------------------------------------------------------------------------------
start_adb_server
start_status_server
start_router
wait_for_device
sync_devices
wait_for_endpoints
send_discovery

while true; do
    sleep "${CHECK_INTERVAL}"

    # adb server lost its all-interfaces binding (e.g. restarted by an
    # adb command without -a)? Restore it before sync_devices so freshly
    # restored port forwardings are not wiped immediately afterwards.
    if bashio::config.true 'expose_adb_port' && ! adb_server_external; then
        bashio::log.info "ADB server not listening on all interfaces - restarting with -a"
        adb kill-server >/dev/null 2>&1
        start_adb_server
    fi

    # Hot-plug: reconcile the device set (provisions new phones, drops
    # vanished ones) without touching the other active devices.
    sync_devices

    # Phones visible on USB but not usable via ADB (USB debugging off /
    # not authorized): log actionable hints on change.
    check_usb_hints

    # Router died?
    if ! router_alive; then
        bashio::log.info "Wyoming router missing - restarting"
        start_router
    fi

    # Status page died?
    if ! status_alive; then
        bashio::log.info "Status page missing - restarting"
        start_status_server
    fi
done
