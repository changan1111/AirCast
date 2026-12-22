#!/bin/bash
# Run ONCE on each Mac editor PC:   bash install_player_link.sh
# Makes the "Open in player" button in AirCast open the original recording in VLC.
set -e
NAS_ROOT="${1:-/Volumes/INGEST/BASEBAND_INGEST}"                 # where the NAS recordings folder is mounted on this Mac
DIR="$HOME/.aircast_player"
APP="$HOME/Applications/AirCastPlayer.app"
mkdir -p "$DIR" "$HOME/Applications"

cat > "$DIR/open.sh" <<SCRIPT
#!/bin/bash
# Opens one recording in VLC. Accepts only a recording file inside the NAS folder.
ROOT="$NAS_ROOT"
url="\$1"
rel="\${url#*rel=}"; rel="\${rel%%&*}"
rel="\$(printf '%b' "\${rel//%/\\\\x}")"
case "\$rel" in *..*|/*) exit 1;; esac
case "\$(echo "\$rel" | tr 'A-Z' 'a-z')" in *.mxf|*.mp4|*.mov) ;; *) exit 1;; esac
file="\$ROOT/\$rel"
if [ ! -f "\$file" ]; then
  osascript -e "display dialog \"The file cannot be reached from this Mac:\n\$file\n\nCheck that \$ROOT is connected in Finder.\" buttons {\"OK\"} with title \"AirCast\""
  exit 1
fi
open -a VLC "\$file"
SCRIPT
chmod +x "$DIR/open.sh"

rm -rf "$APP"
osacompile -o "$APP" -e 'on open location theURL
	do shell script "/bin/bash " & quoted form of (POSIX path of (path to home folder) & ".aircast_player/open.sh") & " " & quoted form of theURL
end open location'
PL="$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes array" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0 dict" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLName string AirCast Player" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes array" "$PL"
/usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes:0 string aircastplayer" "$PL"
/usr/libexec/PlistBuddy -c "Add :LSUIElement bool true" "$PL" 2>/dev/null || true
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP"
echo "Done. In AirCast press Open in player on a recording. The first time, the browser asks to allow it: choose to always allow."
