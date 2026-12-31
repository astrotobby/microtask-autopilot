#!/usr/bin/env bash
# One-command 24/7 local launcher: doctor, dashboard, dealwork receiver, crash restart, $10/day progress.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export AUTOPILOT_RUNTIME="${AUTOPILOT_RUNTIME:-local}"
export AUTOPILOT_ALLOW_PAID_RUNNER="${AUTOPILOT_ALLOW_PAID_RUNNER:-0}"
export AUTOPILOT_ENABLE_CLOUD_AI="${AUTOPILOT_ENABLE_CLOUD_AI:-false}"
export AUTOPILOT_LLM_ROUTER_ENABLED="${AUTOPILOT_LLM_ROUTER_ENABLED:-1}"

PYTHON="${PYTHON:-python3}"
LOG_DIR="$ROOT/data"
mkdir -p "$LOG_DIR"

echo "Running credential doctor (secrets are never printed)..."
"$PYTHON" -m microtask_monitor.doctor || true

health_ok() {
  "$PYTHON" - <<'PY'
import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:8765/api/healthz", timeout=3) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    raise SystemExit(0 if payload.get("ok") is True else 1)
except Exception:
    raise SystemExit(1)
PY
}

dealwork_live() {
  "$PYTHON" - <<'PY'
import json, subprocess, sys
try:
    raw = subprocess.check_output([sys.executable, "-m", "microtask_monitor.doctor", "--json"], text=True)
    payload = json.loads(raw)
except Exception:
    raise SystemExit(1)
for row in payload.get("platforms") or []:
    if row.get("id") == "dealwork" and row.get("status") == "LIVE":
        raise SystemExit(0)
raise SystemExit(1)
PY
}

start_receiver() {
  if ! dealwork_live; then
    echo "Dealwork receiver skipped: no agent token is stored."
    return
  fi
  if pgrep -f "microtask_monitor.dealwork_receiver run" >/dev/null 2>&1; then
    echo "Dealwork receiver already running."
    return
  fi
  nohup "$PYTHON" -m microtask_monitor.dealwork_receiver run >> "$LOG_DIR/dealwork-receiver.log" 2>&1 &
  echo "Dealwork receiver start requested."
}

start_server() {
  if health_ok; then
    echo "Local dashboard already healthy on http://127.0.0.1:8765/"
    return
  fi
  nohup "$PYTHON" -u "$ROOT/microtask_monitor/local_server.py" >> "$LOG_DIR/local-server.log" 2>&1 &
  sleep 4
}

print_target() {
  "$PYTHON" - <<'PY'
import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:8765/api/daily-target", timeout=5) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    print("$10/day recorded progress: received ${:.2f} remaining ${:.2f}".format(
        float(payload.get("received_usd_today") or 0), float(payload.get("remaining_usd") or 0)))
except Exception:
    print("Daily target endpoint is not reachable yet.")
PY
}

start_receiver
start_server

while true; do
  if health_ok; then
    print_target
    start_receiver
  else
    echo "Health check failed. Restarting the local server and receiver if needed."
    start_server
    start_receiver
  fi
  sleep 60
done
