#!/usr/bin/env bash
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0  (Copyright (c) 2026 vjkumar7797; see LICENSE)
# One sleep/wake cycle test. Run on the Lenovo itself (not over SSH — SSH freezes while it sleeps):
#   bash ~/offping/sleep_test.sh
# It sleeps for 60 s, wakes on the RTC alarm, then times how long each part takes to come back.
# Results go to ~/offping/sleep_test.log.
set -uo pipefail
cd "$(dirname "$0")"
. ./.env
LOG=sleep_test.log
SLEEP_S="${SLEEP_S:-60}"
WIFI=$(nmcli -t -f DEVICE,TYPE,STATE device | awk -F: '$2=="wifi" && $3=="connected"{print $1; exit}')

log() { echo "$(date +%T) $*" | tee -a "$LOG"; }
: > "$LOG"
log "before: wifi=$WIFI mem_sleep=$(cat /sys/power/mem_sleep)"
sudo -v || exit 1

log "sleeping for ${SLEEP_S}s (deep), RTC alarm set"
t0=$(date +%s)
sudo rtcwake -m mem -s "$SLEEP_S" >/dev/null 2>&1
t_wake=$(date +%s)
log "woke after $((t_wake - t0))s"

wait_for() {  # name, timeout, command...
  local name=$1 timeout=$2; shift 2
  local start=$(date +%s)
  while ! "$@" >/dev/null 2>&1; do
    if (( $(date +%s) - start > timeout )); then log "FAIL $name: not back after ${timeout}s"; return 1; fi
    sleep 1
  done
  log "ok   $name: $(( $(date +%s) - t_wake ))s after wake"
}

wait_for "wifi connected"     90 bash -c "nmcli -t -f DEVICE,STATE device | grep -q '^$WIFI:connected'"
wait_for "internet"           60 ping -c1 -W2 1.1.1.1
PHONE_HOST=${GATEWAY_URL#http://}; PHONE_HOST=${PHONE_HOST%%:*}
wait_for "tailscale -> phone" 60 tailscale ping -c 1 --timeout 3s "$PHONE_HOST"
wait_for "gateway api"        60 curl -sf -m 5 -u "$GATEWAY_USER:$GATEWAY_PASS" "${GATEWAY_URL}/health"
wait_for "ollama"             30 curl -sf -m 5 http://127.0.0.1:11434/api/tags
wait_for "bridge running"     10 systemctl --user is-active --quiet offping
log "resume log lines from the kernel:"
sudo journalctl -k --since "@$t0" --no-pager -o cat | grep -iE "rtw|usb .*disconnect|PM: suspend|resume|error" | tail -15 | tee -a "$LOG"
log "done"
