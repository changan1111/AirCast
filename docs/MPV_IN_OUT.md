# In/Out in mpv, pieces in AirCast

Mark one or more ranges in your mpv player, press one key, and the pieces arrive in the AirCast clip editor for that recording.
You then join them with the normal piece list (reorder, remove, add pieces from other recordings) and export ONE clip as always.
Export, approval and publishing are unchanged: the export is still cut frame-exact from the original file.

## What you need
* **Plain mpv** (mpv.io), version 0.36 or newer, on each editor PC. Windows and Mac builds behave the same for this. (Not MPV-EASY Player: it may not load scripts the same way.)
* The NAS recordings folder open on the PC (Windows: for example `\\NAS-NAME\INGEST\BASEBAND_INGEST`; Mac: `/Volumes/INGEST/BASEBAND_INGEST`).
* `curl`. It is already part of Windows 10/11 and macOS.
* An AirCast account with the editor or admin role.

## Install (once per PC, 2 minutes)
1. In AirCast open **My mpv token** (the scissors icon next to the sign-out button) and press **Make a token**. Copy the two lines it shows. The token is shown once.
2. Copy the `mpv` folder of the AirCast project to the PC.
3. **Windows:** right-click `install_windows.ps1` > *Run with PowerShell*. **Mac:** in Terminal run `bash install_mac.sh` (add the NAS folder if it is not `/Volumes/INGEST/BASEBAND_INGEST`: `bash install_mac.sh /Volumes/OTHER`).
   It asks for the AirCast address (for example `http://mac-name:PORT`), the NAS folder on that PC, and the token. It then:
   * copies `aircast.lua` into mpv's `scripts` folder (Windows: `%APPDATA%\mpv\scripts`, or `portable_config\scripts` next to `mpv.exe` if that exists; Mac: `~/.config/mpv/scripts`);
   * writes `script-opts/aircast.conf` next to it (an older one is kept as `aircast.conf.bak`);
   * makes the **Open in mpv** button work (a small `aircast-mpv://` link handler, for the current user only).
4. By hand instead: copy `aircast.lua` to the `scripts` folder and `script-opts/aircast.conf` to the `script-opts` folder of mpv's config folder, and edit `server=`, `token=`, `nas_root=`.

HTTP is fine for now. When AirCast is put behind Caddy with HTTPS, change `server=` to the `https://` address. Nothing else changes.

## Use
1. In the AirCast clip editor press **Open in mpv**. mpv opens the original file, paused at your playhead. (If the browser asks, allow it and tick "always".) If nothing opens, run the command shown under the button.
2. In mpv, pause on the **first** frame you want and press **i**. Go to the **last** frame you want and press **o**. Press **a** to keep this range as a piece. Repeat for more pieces.
3. Press **Ctrl+s**. mpv shows what AirCast understood: every piece with its timecodes.
4. Back in the AirCast clip editor, **Pieces from mpv (N)** appears at the top (it appears by itself when you return to the tab). Choose **Add to my clip** (appends them in order, skipping any already in your list) or **Replace my pieces**. Nothing joins your clip until you choose. If your clip would pass 20 pieces, the first ones that fit are added and the rest stay waiting; AirCast says how many.
5. For pieces from another recording: open that recording in the AirCast editor, **Open in mpv** again, mark, **Ctrl+s**. The order across recordings is set in AirCast with the ↑ ↓ buttons.

| Key | Does |
|---|---|
| `i` | set In (the first included frame) |
| `o` | set Out (the last included frame) |
| `a` | add In/Out as a piece, then clear them for the next one |
| `d` | delete the last piece |
| `Ctrl+l` | list the pieces of this file |
| `Ctrl+s` | send ALL pieces of this file to AirCast. If In and Out are both set they count as the last piece |
| `Ctrl+x` | clear everything here |

Keys can be changed in `aircast.conf` (`key_in=` and so on). `i` and `o` replace mpv's own stats and progress keys; Shift+i still shows the stats.

Things to know:
* Pause on the frame before pressing `i` or `o`. The script takes the time of the frame on screen.
* **A new send replaces what you sent before for that recording**, so after a correction send the whole list again. Press `Ctrl+x` then `Ctrl+s` to clear it in AirCast too.
* Pieces are kept per editor: nobody else sees yours.
* The timecodes mpv shows in its messages count from the first frame of the file. After sending, the messages show AirCast's own timecodes (with the file's start timecode).
* A piece with In but no Out, or Out before In, is refused with a message. Up to 50 pieces per send.

## Troubleshooting
| Message | Meaning / fix |
|---|---|
| `token invalid` | The token in `aircast.conf` is wrong or was revoked. Make a new one in AirCast. |
| `curl was not found` | Put the full path in `aircast.conf` (`curl=C:\Windows\System32\curl.exe`). |
| `AirCast did not answer` | Wrong `server=` address, or the PC is not on the newsroom network. Try the address in a browser. |
| `that file is not inside the AirCast NAS folder` | `nas_root=` does not match where the file really is. It must be the folder AirCast reads recordings from. If the PC sees a different path than AirCast does, use `path_map=Z:\recordings=/Volumes/nas/recordings`. |
| `not indexed yet: tick it in Recordings > Today's files` | Manual mode: tick the file in the AirCast Recordings page first. |
| `file not found in AirCast` | The file is not on the NAS folder AirCast knows. |
| `recording not finished yet` | Wait until AirCast shows the recording as complete. |
| `frame rate mismatch` (warning) | mpv reported another rate than the file's (it often reports 50 for interlaced 25). AirCast used the file's own rate; the numbers are right. If the warning appears with a progressive file, check that mpv opened the right file. |
| `marks from mpv are not accepted for this file type` | The frame-check tool could not prove that type exact (see below). Mark it in the AirCast editor instead. |
| Nothing happens on a key | Another script or `input.conf` uses the key. Change `key_*=` in `aircast.conf`. Check the script loaded: mpv console (`) shows `aircast`. |
| Pieces do not appear in AirCast | You are on another recording's page, or you pressed Ctrl+s on another file. The banner shows pieces for the recording that is open. |

## Frame accuracy (for the administrator)
mpv reports a time; AirCast turns it into a frame number on the server with one rule: first frame = `round(time x fps)`; the Out time is the last included frame, so the stored end is `round(time x fps) + 1` (exclusive, like the editor). The file's start timecode is only a display offset.

Before relying on it, run once on an editor PC, with real files from the NAS (an MXF with a start timecode, an interlaced 29.97 file, a 25 fps file, an MP4):
```
python tools/mpv_frame_check.py "Z:\a.mxf" "Z:\b_2997.mxf" "Z:\c.mp4" --n 10
```
It must print `ALL EXACT`. If a file type does not, it prints the exact `AIRCAST_MPV_REFUSE_TYPES=...` line for the server's environment: marks for that type are then refused instead of saved wrong.

## Server settings (optional, environment)
`AIRCAST_MPV_RATE_PER_MINUTE` (default 60 requests per token), `AIRCAST_MPV_REFUSE_TYPES` (default empty), `AIRCAST_MPV_PATH_MAP` (default empty). Every send, clear, token creation and revocation is in the audit log (`mpv.*`).
