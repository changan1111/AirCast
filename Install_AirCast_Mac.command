#!/bin/bash
# ONE-CLICK installer for macOS (no Docker). Double-click this file (first time: right-click > Open, then Open).
# It asks a few questions FIRST, then installs everything: Homebrew (if missing), FFmpeg, Node, Python, PostgreSQL, the database,
# the web screens, your admin login and automatic start at login. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
mkdir -p logs
exec > >(tee -a logs/install.log) 2>&1
say() { printf '\n== %s\n' "$*"; }
bold() { printf '\033[1m%s\033[0m\n' "$*"; }

bold "AirCast one-click installer"
echo "Answer 4 short questions, then leave it running (about 10 to 20 minutes, it downloads programs)."
echo "The Mac may ask for its login password once or twice (for Homebrew): that is normal."
echo

# ---------------------------------------------------------------- questions
DEFAULT_NAS="/Volumes/INGEST/BASEBAND_INGEST"
read -r -p "1/4  Folder where the recordings are (open the NAS in Finder first; e.g. $DEFAULT_NAS): " NAS
NAS="${NAS%/}"
[ -n "$NAS" ] || { echo "A folder is needed. Run the installer again."; exit 1; }
[ -d "$NAS" ] || echo "Note: this Mac cannot open '$NAS' right now. Installation continues; mount the NAS later, or fix AIRCAST_NAS_ROOT in .env.mac."

read -r -p "2/4  Your AirCast admin user name [admin]: " ADMIN
ADMIN="$(printf '%s' "${ADMIN:-admin}" | tr '[:upper:]' '[:lower:]')"
printf '%s' "$ADMIN" | grep -Eq '^[a-z0-9._-]{3,32}$' || { echo "The user name must be 3 to 32 letters, digits, dot, dash or underscore."; exit 1; }
while true; do
  read -r -s -p "3/4  Choose your admin password (12 or more characters, upper and lower case letters and a digit): " PW1; echo
  read -r -s -p "     Type it again: " PW2; echo
  [ "$PW1" = "$PW2" ] || { echo "The two passwords are different. Try again."; continue; }
  if [ "${#PW1}" -ge 12 ] && printf '%s' "$PW1" | grep -q '[a-z]' && printf '%s' "$PW1" | grep -q '[A-Z]' && printf '%s' "$PW1" | grep -q '[0-9]'; then break; fi
  echo "Too weak: it needs 12 or more characters, upper AND lower case letters, and a digit."
done

SAVED="$(grep -E '^AIRCAST_PORT=' .env.mac 2>/dev/null | head -1 | cut -d= -f2 | tr -d '"' || true)"
busy() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }
DEF="${SAVED:-8000}"
if [ -z "$SAVED" ]; then while busy "$DEF"; do DEF=$((DEF+1)); done; fi
while true; do
  read -r -p "4/4  Port for AirCast [$DEF]: " PORT; PORT="${PORT:-$DEF}"
  [[ "$PORT" =~ ^[0-9]{4,5}$ ]] && [ "$PORT" -ge 1024 ] && [ "$PORT" -le 65535 ] || { echo "Type a number from 1024 to 65535."; continue; }
  busy "$PORT" || break
  if [ "$PORT" = "$SAVED" ]; then
    read -r -p "Port $PORT is in use. Is that THIS AirCast, already running? [y/N]: " YN
    [[ "$YN" =~ ^[Yy] ]] && break
  else echo "Port $PORT is already used by another program. Choose another."; fi
done

# ---------------------------------------------------------------- Homebrew
if ! command -v brew >/dev/null 2>&1; then
  for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$("$b" shellenv)" && break; done
fi
if ! command -v brew >/dev/null 2>&1; then
  say "Installing Homebrew (the Mac may ask for its password)"
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$("$b" shellenv)" && break; done
fi
command -v brew >/dev/null 2>&1 || { echo "Homebrew could not be installed. Install it from https://brew.sh, then run this again."; exit 1; }

# ---------------------------------------------------------------- install
say "Installing (programs, database, web screens). Please wait."
bash mac/setup_mac.sh

say "Setting the NAS folder"
python3 - "$ROOT/.env.mac" "$NAS" <<'PYEOF'
import re, sys
path, nas = sys.argv[1], sys.argv[2]
s = open(path).read()
for ch in ('\\', '"', '$', '`'):          # the file is read by the shell: keep these characters literal
    nas = nas.replace(ch, '\\' + ch)
line = 'AIRCAST_NAS_ROOT="' + nas + '"'
s = re.sub(r'(?m)^AIRCAST_NAS_ROOT=.*$', lambda m: line, s)
open(path, "w").write(s)
PYEOF

say "Setting the port"
python3 - "$ROOT/.env.mac" "$PORT" <<'PYEOF'
import re, sys
path, port = sys.argv[1], sys.argv[2]
s = open(path).read()
s, n = re.subn(r'(?m)^AIRCAST_PORT=.*$', 'AIRCAST_PORT=' + port, s)
if not n: s += '\nAIRCAST_PORT=%s\n' % port
s = re.sub(r'(?m)^(AIRCAST_PUBLIC_BASE_URL="?http://localhost:)\d+', lambda m: m.group(1) + port, s)
open(path, "w").write(s)
PYEOF

say "Creating your admin login"
set +e
OUT="$(AIRCAST_NEW_PASSWORD="$PW1" bash mac/create_user_mac.sh "$ADMIN" admin "Administrator" 2>&1)"; RC=$?
set -e
if [ $RC -ne 0 ]; then
  if printf '%s' "$OUT" | grep -qiE 'duplicate|already exists|UniqueViolation'; then echo "The user '$ADMIN' already exists: kept as it is (its password is unchanged)."
  else echo "Could not create the admin login:"; echo "$OUT"; exit 1; fi
else echo "$OUT" | tail -1; fi
unset PW1 PW2

say "Making AirCast start by itself when you log in"
bash mac/install_autostart.sh

# ---------------------------------------------------------------- wait until it answers, then open it
PORT="$(grep -E '^AIRCAST_PORT=' .env.mac | head -1 | cut -d= -f2 | tr -d '"' || true)"; PORT="${PORT:-8000}"
say "Waiting for AirCast to start"
UP=0
for _ in $(seq 1 90); do
  if curl -fsS -m 3 "http://localhost:$PORT/api/health" 2>/dev/null | grep -q '"ok":true'; then UP=1; break; fi
  sleep 2
done
[ $UP -eq 1 ] && open "http://localhost:$PORT" || echo "AirCast did not answer yet. Look at the newest lines in $ROOT/logs, or restart the Mac and try http://localhost:$PORT"
IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"

echo
bold "====================================================="
bold " AirCast is installed."
echo "  On this Mac:       http://localhost:$PORT"
[ -n "$IP" ] && echo "  From other PCs:    http://$IP:$PORT   (allow incoming connections if the Mac asks)"
echo "  Sign in as:        $ADMIN   (you will be asked to keep or change the password)"
echo "  It starts by itself whenever you log in to this Mac. For a Mac that must run unattended: turn on automatic login and keep the NAS mounted at login."
echo "  Install log:       $ROOT/logs/install.log"
bold "====================================================="
