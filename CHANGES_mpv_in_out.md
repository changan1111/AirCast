# AirCast 1.12: In/Out from mpv as pieces. Change notes

Copy each file to the same path in the project. Only these files changed or are new.

## Note about the build prompt
The project already had `018_metrics.sql`, so the new migration is **019_mpv_pieces.sql** (not 018). It is applied like the others (idempotent).

## New files
| File | Goes in | What it is |
|---|---|---|
| 019_mpv_pieces.sql | backend/migrations/ | tables `api_tokens` (hash only) and `recording_pieces` (out_frame exclusive) |
| mpvmarks.py | backend/app/media/ | the rules: path mapping, no traversal, time -> frame, exclusive end, file-type gate (pure, no DB) |
| mpv.py | backend/app/routers/ | token endpoints, `POST /api/mpv/pieces` (Bearer), `GET/DELETE /api/recordings/{id}/pieces` |
| test_24_mpv_marks.py, test_25_mpv_api.py | backend/tests/ | pure-rule tests; API tests incl. "same export as editor pieces" |
| MpvStaged.tsx, MpvOpen.tsx | frontend/src/components/ | "Pieces from mpv (N)" banner; "Open in mpv" button + command |
| MpvToken.tsx | frontend/src/pages/ | "My mpv token" page |
| mpvPieces.ts, mpvPieces.test.ts | frontend/src/ | merge into the clip (20 limit, duplicates), link and command builders, + tests |
| aircast.lua, script-opts/aircast.conf | mpv/ | the mpv script and its settings |
| install_windows.ps1, install_mac.sh, aircast_mpv_open.ps1 | mpv/ | one-time installer per PC; `aircast-mpv://` link handler |
| mpv_frame_check.py | tools/ | frame-accuracy proof (run on an editor PC with real files) |
| MPV_IN_OUT.md | docs/ | install, keys, troubleshooting |

## Changed files (complete files; the changes are small)
| File | Goes in | Change |
|---|---|---|
| main.py | backend/app/ | registers `mpv.router` and `mpv.rec_router` |
| config.py | backend/app/ | 3 settings: `mpv_rate_per_minute`, `mpv_path_map`, `mpv_refuse_types` |
| api.ts | frontend/src/ | types `StagedPiece`, `StagedPieces`, `MpvToken` |
| App.tsx | frontend/src/ | route `/mpv`, scissors link next to sign-out (editor/admin) |
| Editor.tsx | frontend/src/pages/ | imports + `<MpvOpen>` in the header + `<MpvStaged>` banner. Nothing else |

No existing API response changed. Export logic untouched.

## Decisions from your answers
Windows + Mac editors, plain mpv (same script on both); Windows drive letter / Mac `/Volumes/INGEST`; plain HTTP now (change `server=` to https when Caddy is added); tokens never expire, revoke only; over the 20-piece limit the first pieces that fit are added, the rest stay waiting and the editor is told; one-click `aircast-mpv://` link plus a copyable command as fallback.

## Tested here
* `test_24_mpv_marks.py`: 25 checks run and PASS (path mapping, traversal, time -> frame, exclusive end, out < in, 50 limit, file-type gate), using a small pytest stand-in because pytest is not installed here.
* `mpvPieces.test.ts`: 10 checks run and PASS under Node; `mpvPieces.ts` and its test pass `tsc --strict`.
* `tools/mpv_frame_check.py --no-mpv`: exact on generated files: MXF with start timecode, interlaced 29.97 MXF, 25 fps MXF, MP4 (checks the arithmetic against ffprobe frame times; it also shows the start timecode does not shift frame 0).
* The Mac link handler logic (bash) with a fake mpv: path decoding, `..` and absolute paths refused, bad time ignored.
* Python files compile; the new TSX files type-check against a minimal React stub (see below).

## NOT tested (could not be here)
* `test_25_mpv_api.py` and the routers: no PostgreSQL, FastAPI or pytest in this environment. Run `pytest` in `backend/`. Expect to fix small things on first run.
* `npx tsc --noEmit` and `vite build` on the whole frontend: no node_modules here. The three new components passed strict tsc against a crude stub of React; only event-handler parameter types could not be checked.
* **`aircast.lua` has never been run** (no Lua, no mpv). I checked block structure only. mpv's key handling, `time-pos` behaviour and the curl call are from my knowledge of mpv, not observed. Test it first on one PC.
* `mpv_frame_check.py` WITH mpv, the PowerShell scripts, the macOS URL-handler app, the browser prompt for `aircast-mpv://`, real NAS paths, Caddy/HTTPS.

## Assumptions
* mpv 0.36+; mpv's default `rebase-start-time=yes`, so `time-pos` 0 is the first frame of the file (the frame-check tool verifies this per file type).
* The script reads time with `get_property_number("time-pos")` (a full-precision number), not the `/full` text form, and sends it through mpv's JSON writer.
* Script keys override mpv's built-in `i`, `o`, `d`, `a` bindings (a user `input.conf` would still win).
* PCs send paths relative to their own `nas_root` (or mapped through `path_map`); the server needs no knowledge of each PC's mount.
* Staged pieces store the file's own frame numbers as well as timeline frames, and are dropped (not trusted) if the file was replaced.

## Follow-up changes
* `mpv/aircast.lua`: the token now goes to curl on stdin and is no longer written to a temporary file. NOT run (no Lua or mpv here).
* `mpv/install_mac.sh`: the settings file and its backup are readable by their owner only. Syntax checked, not run on a Mac.
* `tools/mpv_frame_check.py`: also compares the picture mpv shows with the real frame (needs ffmpeg). The comparison passed on a generated file using ffmpeg stills; the mpv screenshot step is NOT tested.
