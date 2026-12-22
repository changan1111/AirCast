#!/bin/bash
# Starts AirCast in this Terminal window. Press Ctrl+C to stop everything. (For always-on use mac/install_autostart.sh.)
cd "$(dirname "$0")/.." || exit 1
ROOT="$(pwd)"
[ -f .env.mac ] || { echo "Run mac/setup_mac.sh first."; exit 1; }
mkdir -p logs
if launchctl list 2>/dev/null | grep -q com.aircast; then echo "AirCast is already running as an automatic service. Use mac/uninstall_autostart.sh first."; exit 1; fi
PIDS=""
for s in api worker indexer; do
  bash "$ROOT/mac/run_service.sh" $s >> "$ROOT/logs/$s.log" 2>&1 &
  PIDS="$PIDS $!"
done
trap 'kill $PIDS 2>/dev/null; wait 2>/dev/null; echo; echo "AirCast stopped."; exit 0' INT TERM
PORT="$(grep -E '^AIRCAST_PORT=' .env.mac | head -1 | cut -d= -f2 | tr -d '"' || true)"; PORT="${PORT:-8000}"
echo "AirCast is starting. Open http://localhost:$PORT   (logs: $ROOT/logs)   Ctrl+C to stop."
while true; do
  sleep 5
  for p in $PIDS; do
    kill -0 "$p" 2>/dev/null || { echo "A process stopped. Look at the newest lines in logs/*.log"; kill $PIDS 2>/dev/null; exit 1; }
  done
done
