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
* **Marks are only taken on a paused picture.** Press space, then step with `.` (forward) and `,` (back) to the exact frame, then `i` or `o`. If the video is playing, the script refuses and says so: a mark taken on a running clock cannot be frame-exact.
* **A new send replaces what you sent before for that recording**, so after a correction send the whole list again. Press `Ctrl+x` then `Ctrl+s` to clear it in AirCast too.
* Pieces are kept per editor: nobody else sees yours.
* The timecodes in mpv's messages are the same numbers AirCast shows (the file's start timecode, drop-frame with `;` where the file uses it). If a file has no start timecode, mpv shows the time and frame number counted from the first frame. After sending, the messages show AirCast's own timecodes for each piece.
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
| `pause first (space), then step to the exact frame` | Marks are only taken on a paused picture. Press space, then `.` / `,`, then the key. |
| `could not find the first picture of this file: using mpv's own clock` | Rare file: mpv could not report where the first frame is. The marks use mpv's own clock; check them with `Ctrl+l`. |
| `WARNING: the player's length differs from the file's length` | mpv has a different file open than the one AirCast knows under that name. Check the file. |
| Nothing happens on a key | Another script or `input.conf` uses the key. Change `key_*=` in `aircast.conf`. Check the script loaded: mpv console (`) shows `aircast`. |
| Pieces do not appear in AirCast | You are on another recording's page, or you pressed Ctrl+s on another file. The banner shows pieces for the recording that is open. |

## Frame accuracy (for the administrator)
mpv reports a time; AirCast turns it into a frame number on the server with one rule: first frame = the **nearest** frame to the time; the Out time is the last included frame, so the stored end is that frame **+ 1** (exclusive, like the editor). The file's exact frame rate is used (for example 30000/1001), never the rounded number mpv sends. The file's start timecode is only a display offset.

Two rules in the mpv script make the time trustworthy:
1. **Only on a paused picture** (see above), so the time is the time of the frame on screen.
2. **Time is counted from the first video frame of the file.** mpv's clock does not always start at the first picture (a file whose timestamps start late, audio that starts before the video). Once per file the script asks mpv where the first frame is and subtracts it. mpv's own frame counter is not used: it is wrong for such files (it said frame 90005 for what is frame 5).

`tools/mpv_frame_check.py` proves it with real mpv. It runs the **real `aircast.lua`** and, for sampled frames (the first, GOP edges, the middle, the last frames, random ones), compares FFmpeg's truth with what the script reports after a seek, after stepping forward with `.`, after stepping back with `,`, and with the picture mpv actually shows, using the same conversion the server uses.

Run it on a few real files from each recorder type before the first live use (needs Python, mpv, FFmpeg/ffprobe and `numpy`; it only reads files):
```
python tools/mpv_frame_check.py "Z:\a.mxf" "Z:\b_2997.mxf" "Z:\c.mp4" --samples 16
python tools/mpv_frame_check.py --synthetic C:\temp\chk        # also checks generated MP4 files
```
It must end with `All N file(s) exact`. If a file type is not exact, it prints the exact `AIRCAST_MPV_REFUSE_TYPES=...` line for the server's environment: marks for that type are then refused instead of saved wrong.

Result on the test files made for this project (real mpv 0.37; 12 positions per file; every one exact in all four checks):

| File | Result |
|---|---|
| MXF 25 fps with start timecode 11:00:00:00 | exact |
| MXF interlaced 29.97 fps drop-frame | exact |
| MXF 25 fps, 40 s (positions up to frame 999) | exact |
| MP4 with B-frames, 25 fps and 29.97 fps | exact |
| MP4 whose timestamps start at one hour | exact (without rule 2 every mark would be 90000 frames off) |

## Server settings (optional, environment)
`AIRCAST_MPV_RATE_PER_MINUTE` (default 60 requests per token; many sends at the same moment for one recording are safe: they queue), `AIRCAST_MPV_REFUSE_TYPES` (default empty), `AIRCAST_MPV_PATH_MAP` (default empty). Every send, clear, token creation and revocation is in the audit log (`mpv.*`).
