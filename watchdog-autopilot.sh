#!/usr/bin/env bash
# Linux/macOS counterpart of watchdog-autopilot.ps1.
# Restarts only the known local_server.py process after two failed health checks.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$ROOT/microtask_monitor/local_server.py"
export AUTOPILOT_RUNTIME="${AUTOPILOT_RUNTIME:-local}"
export AUTOPILOT_ALLOW_PAID_RUNNER="${AUTOPILOT_ALLOW_PAID_RUNNER:-0}"
export AUTOPILOT_ENABLE_CLOUD_AI="${AUTOPILOT_ENABLE_CLOUD_AI:-false}"
LOG_DIR="$ROOT/data"
LOG_PATH="$LOG_DIR/watchdog.log"
FAILURE_PATH="$LOG_DIR/watchdog-health-failures.txt"
INTERVAL_SECONDS="${WATCHDOG_INTERVAL_SECONDS:-180}"
ONCE=0

if [[ "${1:-}" == "--once" ]]; then
  ONCE=1
fi

mkdir -p "$LOG_DIR"

log() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG_PATH"
}

failure_count() {
  if [[ -f "$FAILURE_PATH" ]]; then
    tr -cd '0-9' < "$FAILURE_PATH" | awk '{print ($0 == "" ? 0 : $0)}'
  else
    echo 0
  fi
}

set_failure_count() {
  printf '%s\n' "$1" > "$FAILURE_PATH"
}

known_pids() {
  pgrep -f "$TARGET" || true
}

health_ok() {
  python3 - <<'PY'
import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:8765/api/healthz", timeout=3) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    raise SystemExit(0 if payload.get("ok") is True and (payload.get("scheduler") or {}).get("alive") is True else 1)
except Exception:
    raise SystemExit(1)
PY
}

port_owner_unknown() {
  local known="$1"
  python3 - "$known" <<'PY'
import os, sys
known = {int(x) for x in sys.argv[1].split() if x.isdigit()}
owners = set()
try:
    import subprocess
    out = subprocess.check_output(["ss", "-ltnp"], text=True, stderr=subprocess.DEVNULL)
except Exception:
    raise SystemExit(0)
for line in out.splitlines():
    if ":8765" not in line:
        continue
    for part in line.split():
        if "pid=" in part:
            try:
                owners.add(int(part.split("pid=")[1].split(",")[0].rstrip(")")))
            except ValueError:
                pass
unknown = owners - known
raise SystemExit(1 if unknown else 0)
PY
}

cycle() {
  local pids healthy failures
  pids="$(known_pids | tr '\n' ' ')"
  if health_ok; then
    set_failure_count 0
    log "Agent and scheduler healthy; process count=$(echo $pids | wc -w)."
    return
  fi
  failures=$(( $(failure_count) + 1 ))
  set_failure_count "$failures"
  if [[ -n "${pids// /}" && "$failures" -lt 2 ]]; then
    log "Health check failed ($failures/2); known agent process retained for one recovery interval."
    return
  fi
  if [[ -n "${pids// /}" ]]; then
    log "Health check failed $failures consecutive times; restarting only the known local_server.py process."
    # shellcheck disable=SC2086
    kill $pids 2>/dev/null || true
    sleep 3
  fi
  if ! port_owner_unknown "$pids"; then
    log "Port 8765 is owned by an unrecognized process; no process was terminated and no duplicate was launched."
    return
  fi
  log "Agent unavailable; starting local_server.py."
  nohup python3 -u "$TARGET" >> "$LOG_DIR/local-server.log" 2>&1 &
  log "Agent launcher started."
}

while true; do
  cycle || log "Watchdog cycle error"
  if [[ "$ONCE" -eq 1 ]]; then
    break
  fi
  sleep "$INTERVAL_SECONDS"
done
