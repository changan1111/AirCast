#!/bin/bash
# Run ONCE on each Mac editor PC:   bash install_mac.sh [NAS_FOLDER]      (default NAS folder: /Volumes/INGEST/BASEBAND_INGEST)
# 1) puts the AirCast script into mpv   2) writes your settings   3) makes the "Open in mpv" button in AirCast work (aircast-mpv:// link)
set -e
NAS_ROOT="${1:-}"
if [ -z "$NAS_ROOT" ]; then
  read -r -p "Recordings folder on this Mac [/Volumes/INGEST/BASEBAND_INGEST]: " NAS_ROOT
  NAS_ROOT="${NAS_ROOT:-/Volumes/INGEST/BASEBAND_INGEST}"
fi
NAS_ROOT="${NAS_ROOT%/}"
HERE="$(cd "$(dirname "$0")" && pwd)"

MPV=""
for c in /opt/homebrew/bin/mpv /usr/local/bin/mpv /Applications/mpv.app/Contents/MacOS/mpv "$(command -v mpv 2>/dev/null)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then MPV="$c"; break; fi
done
if [ -z "$MPV" ]; then
  echo "mpv was not found. Install it first (for example:  brew install mpv ), then run this again."
  exit 1
fi

read -r -p "AirCast address, exactly as you open it in the browser, with its port (http://NAME:PORT): " SERVER
read -r -p "Your mpv token (AirCast: user menu > My mpv token). Press Enter to add it later: " TOKEN

CONF="$HOME/.config/mpv"
mkdir -p "$CONF/scripts" "$CONF/script-opts"
cp "$HERE/aircast.lua" "$CONF/scripts/aircast.lua"
if [ -f "$CONF/script-opts/aircast.conf" ]; then cp "$CONF/script-opts/aircast.conf" "$CONF/script-opts/aircast.conf.bak"; chmod 600 "$CONF/script-opts/aircast.conf.bak"; fi
cat > "$CONF/script-opts/aircast.conf" <<CONF_EOF
server=$SERVER
token=$TOKEN
nas_root=$NAS_ROOT
CONF_EOF
chmod 600 "$CONF/script-opts/aircast.conf"     # holds the token: this user only

# --- the aircast-mpv:// link
DIR="$HOME/.aircast_mpv"
APP="$HOME/Applications/AirCastMpv.app"
mkdir -p "$DIR" "$HOME/Applications"
cat > "$DIR/open.sh" <<'SCRIPT'
#!/bin/bash
# Opens one recording in mpv, paused at the playhead. Accepts only a recording file inside the NAS folder.
ROOT="__ROOT__"
MPV="__MPV__"
url="$1"
echo "$(date) $url" >> "$HOME/.aircast_mpv/open.log"
rel="${url#*rel=}"; rel="${rel%%&*}"
rel="$(printf '%b' "${rel//%/\\x}")"
t=0
case "$url" in *"&t="*) t="${url##*&t=}"; t="${t%%&*}";; esac
case "$t" in ''|*[!0-9.]*) t=0;; esac
case "$rel" in *..*|/*) exit 1;; esac
case "$(echo "$rel" | tr 'A-Z' 'a-z')" in *.mxf|*.mp4|*.mov) ;; *) exit 1;; esac
file="$ROOT/$rel"
if [ ! -f "$file" ]; then
  osascript -e "display dialog \"The file cannot be reached from this Mac:\n$file\n\nCheck that $ROOT is connected in Finder.\" buttons {\"OK\"} with title \"AirCast\""
  exit 1
fi
nohup "$MPV" --pause --start="$t" "$file" >> "$HOME/.aircast_mpv/open.log" 2>&1 &
SCRIPT
sed -i '' -e "s|__ROOT__|$NAS_ROOT|" -e "s|__MPV__|$MPV|" "$DIR/open.sh"
chmod +x "$DIR/open.sh"

rm -rf "$APP"
osacompile -o "$APP" -e 'on open location theURL
	do shell script "/bin/bash " & quoted form of (POSIX path of (path to home folder) & ".aircast_mpv/open.sh") & " " & quoted form of theURL
end open location'
PL="$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes array" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0 dict" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLName string AirCast mpv" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes array" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes:0 string aircast-mpv" "$PL"
/usr/libexec/PlistBuddy -c "Add :LSUIElement bool true" "$PL" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string local.aircast.mpv" "$PL" 2>/dev/null || /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier local.aircast.mpv" "$PL"
# Changing Info.plist breaks the signature osacompile made, and macOS then refuses to start the app: sign it again.
xattr -cr "$APP"
codesign --force --deep --sign - "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP"

echo ""
echo "Done."
echo "  mpv:      $MPV"
echo "  settings: $CONF/script-opts/aircast.conf"
if [ -z "$TOKEN" ]; then echo "  Add your token to that file (token=...) before you send pieces."; fi
echo "In AirCast, press 'Open in mpv' in the editor. The first time, the browser asks to allow it: choose to always allow."
echo "Testing the link now: a box saying the test file cannot be reached means it works."
open "aircast-mpv://open?rel=aircast_link_test.mov&t=0"
