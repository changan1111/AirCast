# In/Out from mpv: reliability build. What changed on top of your version

Copy each file to the same path in your project (your frontend, migration 019, installers and the rest of the server code are unchanged).

| File | Goes in | Change |
|---|---|---|
| aircast.lua | mpv/ | **Replaced.** Same options, keys, messages, path handling and "Ctrl+x then Ctrl+s clears AirCast" as before, plus: marks only on a **paused** picture; the time is counted from the file's **first video frame** (fixes files whose mpv clock starts late); on-screen timecodes equal AirCast's (start timecode, drop-frame `;`); the token and body go to curl on its standard input (no longer on the command line or in a temp file); a 6 s guard so a failed first-frame probe can never block marking; a probe mode used by the frame-check tool |
| mpv.py | backend/app/routers/ | **Two fixes.** (1) The recording row is locked while pieces are saved: 24 simultaneous sends gave 19 server errors before, 0 now. (2) A warning when the length mpv reports differs from the file's length (the wrong file is open). The script also sends its version, kept in the audit log |
| mpv_frame_check.py | tools/ | **Replaced.** Runs the real aircast.lua; checks seeking, `.` and `,` stepping and the picture shown; uses the server's own `convert_piece`; prints `AIRCAST_MPV_REFUSE_TYPES=...` when a type is not exact |
| test_26_mpv_reliability.py | backend/tests/ | **New**, 5 tests: simultaneous sends (they fail without the lock), wrong-file warning, NaN/Infinity never crash, audit log |
| aircast.conf | mpv/script-opts/ | adds `require_pause` and `curl_extra_args` (commented) |
| MPV_IN_OUT.md | docs/ | pause rule, first-frame rule, how to run the frame check, measured results, 3 new messages |

Statements in `CHANGES_mpv_in_out.md` that no longer apply: "aircast.lua never run", "API tests never run", "frame check never run with mpv". All of them were run (below).

## Tested (real mpv 0.37, PostgreSQL 16, FFmpeg 6.1)
* Frame check, 6 files x 12 positions, 4 checks each (seek, `.` step, `,` step, picture shown): MXF 25 fps with start timecode, MXF interlaced 29.97 drop-frame, MXF 40 s, MP4 B-frames 25 fps and 29.97 fps, MP4 whose timestamps start at one hour. **All exact.** Your version's own tool flags the one-hour MP4 as wrong (frame 90000 instead of 0); this build is exact on it.
* End to end, real keys, real curl, real server: paused marks store the same frames as your version (`990010 -> 990026`, `990100 -> 990126`, drop-frame `1078950 -> 1078980`); marking while playing is refused and stores nothing; Ctrl+x then Ctrl+s clears the server list; bad token, path outside the NAS, server down, one mark only, nothing to send: each gives a clear message; wrong-length warning; `require_pause=yes/no` read correctly.
* Backend: your 49 tests + 5 new = 54 pass. Whole backend suite in one session: **251 passed, 5 failed**; the 5 are exactly the 5 that also fail on your original project (a stale preset test, two in test_07, two in test_23), none are mpv tests.

## Not tested
* Windows PowerShell scripts and the Windows installer (no PowerShell here), the Mac installer's last steps, and the frontend in a browser.
* Your real recordings: the test files are synthetic. Run `tools/mpv_frame_check.py` on a few real files of each recorder type once before live use.
* A real NAS, and Windows editors' PCs.
