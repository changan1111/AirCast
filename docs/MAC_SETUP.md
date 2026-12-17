# One-click install

1. Copy the whole AirCast folder to a simple place (Windows: `C:\AirCast`, NOT inside OneDrive; Mac: your home folder).
2. **Windows:** double-click `Install_AirCast_Windows.bat`.   **Mac:** double-click `Install_AirCast_Mac.command` (first time: right-click > Open > Open).
3. Answer the questions (NAS folder, admin user name and password, and on Windows whether other PCs may connect), then leave it running for 10 to 20 minutes. Say Yes to any Windows permission windows.
4. Your browser opens AirCast when it is ready. Sign in with the admin login you chose.

It installs the programs it needs (FFmpeg, Node, Python, PostgreSQL; Homebrew on a Mac), creates the database, builds the screens, creates your admin login, and makes AirCast start by itself whenever you log in. Running it again is safe; it keeps your settings and users. If something fails, the message says what, and everything is also written to `logs\install.log`.

The step-by-step instructions below are the same thing done by hand, for when you want control.

# Running AirCast on a Mac (no Docker)

Everything runs as ordinary programs on the Mac: PostgreSQL, the web/API server, the worker (FFmpeg jobs) and the indexer (NAS scan).
The scripts are in `mac/`. You need Homebrew (https://brew.sh) and an administrator login.

## Install (once)
```bash
cd aircast
mac/setup_mac.sh                      # installs FFmpeg, Node and the newest PostgreSQL (18/17/16); picks the newest Python 3.14/3.13/3.12 that works; builds the screens; creates the database
open -e .env.mac                      # check AIRCAST_NAS_ROOT (default /Volumes/INGEST/BASEBAND_INGEST). Mount the NAS in Finder first
mac/create_user_mac.sh admin admin    # asks for a password (12+ characters)
```
If a script says "permission denied": `chmod +x mac/*.sh`.

## Which Python and PostgreSQL
Setup uses the newest Python you already have among **3.14, 3.13 and 3.12** (your other Pythons are left alone); if the AirCast packages do not install on it, it tries the next one, and if none works it installs one with Homebrew. AirCast runs in its own folder (`backend/.venv`). PostgreSQL: the newest of 18, 17, 16 that is installed or that Homebrew offers; nothing to do by hand.

## Run
```bash
mac/start_mac.sh                      # runs in this Terminal window; Ctrl+C stops it
```
Open **http://localhost:8000**. Other computers on the network use `http://<this-mac's-address>:8000`.
Logs: `logs/api.log`, `logs/worker.log`, `logs/indexer.log`.

## Always on (starts by itself at login, restarts if a part stops)
```bash
mac/install_autostart.sh              # remove with mac/uninstall_autostart.sh
```
For an unattended Mac: turn on automatic login for this user, add the NAS share to Login Items so it is mounted at login, and keep the
Mac from sleeping (System Settings > Energy). macOS may ask once whether Python may access files on a network volume: allow it.

## Things to know
* **Plain http.** The login cookie is not marked Secure in this setup, and traffic on the network is not encrypted. Fine for testing on a
  trusted office network; add HTTPS (docs/DEPLOYMENT.md, Caddy) before wider use.
* **NAS must be read-only.** `AIRCAST_NAS_REQUIRE_READONLY` is false because a Finder mount is writable. Make the share read-only
  (read-only SMB account or read-only mount) and then set it to true.
* **YouTube connect** must be done in the browser on this Mac at `http://localhost:8000` (Google allows http only for localhost).
  Put the client id and secret in `.env.mac`, restart, then Admin > Publishing > Connect YouTube.
* **Series folders.** Your layout `.../<channel>/DD-MM-YYYY` makes each day a separate series, so a recording that crosses midnight will not
  chain to the next day. Set `AIRCAST_SERIES_REGEX` in `.env.mac` if the file names identify the stream.
* **Updating** (new zip): stop AirCast, copy the new folder over, run `mac/setup_mac.sh` again (it keeps `.env.mac` and the database), start again.
* **Backup**: `tools/backup_db.sh` (edit the connection first) and copy `~/AirCast-data/exports` if you need the clips.

## Lower-third fonts
The settings file points `AIRCAST_FONT_LATIN` and `AIRCAST_FONT_TAMIL` at the usual system fonts. If a branded clip or the template preview fails with a font error, change those two lines to any bold Latin font and any Tamil font installed on this computer.
