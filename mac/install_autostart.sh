#!/bin/bash
# Makes AirCast start by itself when you log in to this Mac, and restart if a part stops.
# Uses launchd LaunchAgents (no sudo). For a Mac that must run unattended: turn on automatic login for this user,
# and keep the NAS share mounted at login (System Settings > General > Login Items).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
[ -f .env.mac ] || { echo "Run mac/setup_mac.sh first."; exit 1; }
mkdir -p logs "$HOME/Library/LaunchAgents"
python3 - "$ROOT" "$HOME" <<'PYEOF'
import plistlib, sys
root, home = sys.argv[1], sys.argv[2]
for svc in ("api", "worker", "indexer"):
    d = {"Label": "com.aircast." + svc,
         "ProgramArguments": ["/bin/bash", root + "/mac/run_service.sh", svc],
         "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 20,
         "StandardOutPath": root + "/logs/" + svc + ".log", "StandardErrorPath": root + "/logs/" + svc + ".log",
         "WorkingDirectory": root}
    with open("%s/Library/LaunchAgents/com.aircast.%s.plist" % (home, svc), "wb") as f:
        plistlib.dump(d, f)
PYEOF
for s in api worker indexer; do
  launchctl unload "$HOME/Library/LaunchAgents/com.aircast.$s.plist" 2>/dev/null || true
  launchctl load "$HOME/Library/LaunchAgents/com.aircast.$s.plist"
done
PORT="$(grep -E '^AIRCAST_PORT=' .env.mac | head -1 | cut -d= -f2 | tr -d '"' || true)"; PORT="${PORT:-8000}"
echo "AirCast now starts automatically at login. Open http://localhost:$PORT . Logs: $ROOT/logs"
