# One-click install

1. Copy the whole AirCast folder to a simple place (Windows: `C:\AirCast`, NOT inside OneDrive; Mac: your home folder).
2. **Windows:** double-click `Install_AirCast_Windows.bat`.   **Mac:** double-click `Install_AirCast_Mac.command` (first time: right-click > Open > Open).
3. Answer the questions (NAS folder, admin user name and password, and on Windows whether other PCs may connect), then leave it running for 10 to 20 minutes. Say Yes to any Windows permission windows.
4. Your browser opens AirCast when it is ready. Sign in with the admin login you chose.

It installs the programs it needs (FFmpeg, Node, Python, PostgreSQL; Homebrew on a Mac), creates the database, builds the screens, creates your admin login, and makes AirCast start by itself whenever you log in. Running it again is safe; it keeps your settings and users. If something fails, the message says what, and everything is also written to `logs\install.log`.

The step-by-step instructions below are the same thing done by hand, for when you want control.

# Running AirCast on Windows (no Docker)

Everything runs as ordinary programs: PostgreSQL, the web/API server, the worker (FFmpeg jobs) and the indexer (NAS scan).
The scripts are in `windows\`. Each has a `.bat` you can double-click (they run the matching `.ps1`).
Windows 10/11, an administrator login, internet for the first setup.

## Before you start
**Do not keep the AirCast folder inside OneDrive** (Desktop and Documents are often synced). Setup creates thousands of small files and a settings file with passwords, which OneDrive would upload and may lock. Copy the folder to `C:\AirCast` and run everything from there. Keep a few GB of disk free.

## Install (once)
1. Double-click `windows\setup_windows.bat`. It installs, through winget, whatever is missing: **FFmpeg, Node.js and the newest PostgreSQL** (18, else 17, else 16). The PostgreSQL installer opens a normal setup
   window: keep the defaults and **remember the `postgres` password** you choose. Setup then asks for that password once and creates the AirCast database and user itself.
2. **Python:** setup uses the newest Python you already have among **3.14, 3.13 and 3.12** (it never removes or changes your other Pythons). If the AirCast packages do not install on that one it
   automatically tries the next one, and if none works it installs one with winget (3.14 first, then 3.13, then 3.12). AirCast runs in its own private folder (`backend\.venv`).
3. Open `.env.windows` in Notepad and set `AIRCAST_NAS_ROOT` to the share, written as `\\NAS-NAME\INGEST\BASEBAND_INGEST`.
4. Run `windows\create_user_windows.bat admin admin` (asks for a password, 12+ characters).

## Run
Double-click `windows\start_windows.bat` (a window stays open; Ctrl+C stops AirCast), then open **http://localhost:8000**.
Logs: `logs\api.err.log` (uvicorn writes its messages there), `logs\worker.err.log`, `logs\indexer.err.log`, and the matching `.out.log` files.
The previous run's log is kept as `.prev`.

Other PCs: run `windows\open_firewall.bat` **as administrator** once, then use `http://<this-pc-name>:8000`.

## Always on
`windows\install_autostart.bat` creates three Task Scheduler tasks (`AirCast-api`, `-worker`, `-indexer`) that start when you log in and restart
if they stop. Remove with `windows\uninstall_autostart.bat`. For an unattended PC: automatic sign-in for this user, no sleep, and the NAS login
stored with `cmdkey /add:NAS-NAME /user:USER /pass:PASSWORD` so background tasks can open the share.

## How it differs from the Mac setup
| | Mac | Windows |
|---|---|---|
| Programs installed with | Homebrew | winget (PostgreSQL by its own installer) |
| Scripts | bash (`mac/*.sh`) | PowerShell (`windows\*.ps1`, `.bat` wrappers) |
| Settings file | `.env.mac` | `.env.windows` |
| Always on | launchd LaunchAgents | Task Scheduler tasks |
| NAS path | `/Volumes/INGEST/BASEBAND_INGEST` | `\\NAS-NAME\INGEST\BASEBAND_INGEST` (UNC, not a mapped drive) |
| Data folder | `~/AirCast-data` | `C:\AirCastData` |
| NAS read-only check | off until the share is mounted read-only | off; use a read-only NAS account |

## Same on both
Plain http on port 8000 (add HTTPS before wider use), connect YouTube from the machine's own browser at `http://localhost:8000`,
midnight/series folder note (see the comments in the settings file), updating = copy the new folder over and run setup again.

## Lower-third fonts
The settings file points `AIRCAST_FONT_LATIN` and `AIRCAST_FONT_TAMIL` at the usual system fonts. If a branded clip or the template preview fails with a font error, change those two lines to any bold Latin font and any Tamil font installed on this computer.

## Tamil text (FriBiDi)
Tamil vowel signs need Pillow's Raqm text engine, which on Windows needs `fribidi-0.dll`. It is bundled in `backend\app\vendor\win64\` and loaded automatically
when the API or worker starts. To check, in `backend`: `.venv\Scripts\python.exe -c "from PIL import features; print(features.check('raqm'))"` should print `True`
(run it from the `backend` folder with `import app` first if you want to test the automatic loading: `.venv\Scripts\python.exe -c "import app; from PIL import features; print(features.check('raqm'))"`).
If it prints `False`, copy `fribidi-0.dll` next to the `python.exe` inside `backend\.venv\Scripts` and restart the worker. Exports made before the fix keep the broken text: export them again.
