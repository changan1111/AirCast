#!/bin/bash
# One-time setup on macOS (no Docker). Safe to run again. Needs Homebrew (https://brew.sh).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
say() { printf '\n== %s\n' "$*"; }
command -v brew >/dev/null || { echo "Homebrew is not installed. Install it from https://brew.sh, then run this again."; exit 1; }

say "1/6 Installing programs (PostgreSQL, FFmpeg, Node, FriBiDi for Tamil text). Python is chosen in step 4."
for p in ffmpeg node fribidi; do brew list "$p" >/dev/null 2>&1 || brew install "$p"; done
PGF=""
for v in 18 17 16; do if brew list "postgresql@$v" >/dev/null 2>&1; then PGF="postgresql@$v"; break; fi; done      # newest already installed
if [ -z "$PGF" ]; then
  for v in 18 17 16; do                                                                                           # else the newest Homebrew has
    if brew info "postgresql@$v" >/dev/null 2>&1 && brew install "postgresql@$v"; then PGF="postgresql@$v"; break; fi
  done
fi
[ -n "$PGF" ] || { echo "Could not install PostgreSQL with Homebrew."; exit 1; }
echo "Using $PGF"
export PATH="$(brew --prefix "$PGF")/bin:$PATH"
brew services start "$PGF" >/dev/null 2>&1 || true
for i in $(seq 1 30); do pg_isready -q && break; sleep 1; done
pg_isready -q || { echo "PostgreSQL did not start. Try: brew services restart $PGF"; exit 1; }

say "2/6 Creating the settings file (.env.mac)"
if [ ! -f .env.mac ]; then
  DBPASS="$(openssl rand -hex 16)"
  KEY="$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n')"
  FF="$(command -v ffmpeg)"; FP="$(command -v ffprobe)"
  sed -e "s|__DBPASS__|$DBPASS|g" -e "s|__TOKENKEY__|$KEY|g" -e "s|__DATADIR__|$HOME/AirCast-data|g" -e "s|__ROOT__|$ROOT|g" \
      -e "s|__FFMPEG__|$FF|g" -e "s|__FFPROBE__|$FP|g" mac/env.mac.template > .env.mac
  chmod 600 .env.mac
  echo "created .env.mac (open it and check AIRCAST_NAS_ROOT)"
else
  echo ".env.mac already exists: kept as it is"
fi
set -a; . ./.env.mac; set +a

say "3/6 Creating the database"
if ! psql -d postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname='aircast'" | grep -q 1; then psql -d postgres -qc "CREATE ROLE aircast LOGIN"; fi
psql -d postgres -qc "ALTER ROLE aircast PASSWORD '${AIRCAST_DB_PASSWORD}'"
psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='aircast'" | grep -q 1 || createdb -O aircast aircast

say "4/6 Choosing Python and installing the packages"
try_python() {   # $1 = a python; succeeds only if a fresh venv AND all packages install with it
  rm -rf backend/.venv
  "$1" -m venv backend/.venv || return 1
  backend/.venv/bin/pip install -q --upgrade pip || return 1
  backend/.venv/bin/pip install -q -r backend/requirements.txt || return 1
}
USED=""
for v in 3.14 3.13 3.12; do                                  # newest already-installed Python first (other Pythons are left alone)
  for cand in "$(command -v python$v 2>/dev/null || true)" "$(brew --prefix python@$v 2>/dev/null || true)/bin/python$v"; do
    [ -n "$cand" ] && [ -x "$cand" ] || continue
    echo "Trying $cand"
    if try_python "$cand"; then USED="$cand"; break 2; else echo "  the packages did not install on this Python; trying the next one"; fi
  done
done
if [ -z "$USED" ]; then                                      # none worked or none installed: install via Homebrew, newest first
  for v in 3.14 3.13 3.12; do
    brew list "python@$v" >/dev/null 2>&1 || brew install "python@$v" || continue
    cand="$(brew --prefix python@$v)/bin/python$v"; [ -x "$cand" ] || continue
    echo "Trying $cand"
    if try_python "$cand"; then USED="$cand"; break; fi
  done
fi
[ -n "$USED" ] || { echo "No Python 3.12 to 3.14 could install the AirCast packages. Send me the messages above."; exit 1; }
echo "Using $("$USED" --version) at $USED"

say "5/6 Building the web screens"
(cd frontend && npm ci --no-audit --no-fund && npm run build)

say "6/6 Preparing folders and the database tables"
mkdir -p "$AIRCAST_DATA_DIR" logs
(cd backend && .venv/bin/python -m app.cli migrate)

PORT="${AIRCAST_PORT:-8000}"
cat <<MSG

Setup finished. Next:
  1. Open .env.mac and check AIRCAST_NAS_ROOT (the NAS must be mounted in Finder).
  2. Create your admin login:   mac/create_user_mac.sh admin admin
  3. Start AirCast:             mac/start_mac.sh
  4. Open  http://localhost:$PORT
  5. Optional, to start automatically when this Mac logs in:  mac/install_autostart.sh
MSG
