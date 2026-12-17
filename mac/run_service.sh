#!/bin/bash
# Runs ONE AirCast process:  run_service.sh api | worker | indexer   (used by start_mac.sh and by launchd)
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
set -a; . "$ROOT/.env.mac"; set +a
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$ROOT/backend"
case "${1:-}" in
  api)     exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${AIRCAST_PORT:-8000}" --proxy-headers ;;
  worker)  exec .venv/bin/python -m app.worker ;;
  indexer) exec .venv/bin/python -m app.indexer ;;
  *) echo "usage: run_service.sh api|worker|indexer"; exit 2 ;;
esac
