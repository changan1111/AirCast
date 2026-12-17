# Test strategy

| Layer | What | Where |
|---|---|---|
| Unit | timecode maths (drop-frame, rollover), timeline/gap policy | Phase 0 toolkit + `frontend/src/timecode.test.ts` (same vectors) |
| Component | indexer rules, job queue (exclusive claim, dedupe, recovery), security | `backend/tests/test_01..02, test_04` |
| Media | frame-exact export (MD5 of every frame vs source, input and decode modes, across chunks), A/V length, first/last frame vs proxy | `test_03_export.py` |
| Fault injection | NAS removed mid-run, SIGKILL of a real worker process mid-export, disk floor, cancel | `test_04_recovery.py`, `test_01_indexer.py` |
| Integrity/audit | SHA-256 of originals before/after the whole session; append-only audit | `test_zz_audit_integrity.py` |
| Acceptance report | maps the 20 required tests to evidence rows | `acceptance/run_acceptance.py` → `ACCEPTANCE_REPORT.md` |

Run: `cd backend && pytest tests` (needs PostgreSQL and ffmpeg; first run generates ~1 min of synthetic MXF, cached in `/tmp/aircast_syn_cache`). Env: `AIRCAST_TEST_DB`, `AIRCAST_TEST_ADMIN_DB`.
The suite creates and **drops** the database `aircast_test`; never point it at production.

Limits of this evidence: synthetic media (test pattern + noise), one CPU, no NAS latency, no live recorder, no real browsers (frontend verified by typecheck, unit tests and build only). Real-media and browser tests are listed in PRODUCTION_READINESS.md.


## Phase 2 tests (`backend/tests/test_05_phase2.py`)
| ID | What is proven |
|---|---|
| P2-01 | 9:16 crop at 0 / 0.5 / 1.0 matches an independently cropped source region (PSNR margin > 5 dB over the wrong positions) |
| P2-02 | 5 auto candidates; exact-frame pick (and rejection of intro/outro or out-of-range frames); upload processing (cover-crop, JPEG ≤ 2 MB, no EXIF); garbage/SVG/oversize rejected; other editor refused |
| P2-03 | title/checklist enforced; editors cannot approve; submitter cannot approve own; reject needs a reason; edit after approval voids it; audit events |
| P2-04 | asset validation (fake image/video, over-long intro), admin-only, template validation, duplicate name, delete-in-use, versioning |
| P2-05 | branded export: frame count = intro + clip + outro, measured pixel regions for logo / lower-third timing / untouched picture / intro and outro colours, A/V in step, edges verified, dedupe distinguishes branding |
| P2-06 | with intro and outro present, the clip frames are MD5-identical to the source (production builder, lossless test mode) |
Also: Tamil + Latin lower-third rendering (visually inspected), template preview endpoint for 16:9 and 9:16.


## Phase 3 tests (`backend/tests/test_06_publishing.py`, platforms faked in `tests/fakeplatforms.py`)
| ID | Proves |
|---|---|
| T13 | publish to all four platforms: explicit YouTube privacy/made-for-kids/paid-placement, thumbnail, Reels metadata, X text, ids + URLs stored |
| T14 | one platform rejects, the other succeeds; no blind retry; retry resumes without re-uploading; one post |
| T15 | expired token refreshed; X refresh-token rotation; refused refresh → account needs reconnecting, creation/retry blocked, reconnect + retry works |
| T16 | connection cut mid-upload (resumed, every byte sent once); lost final response on YouTube/Facebook/Instagram reconciled; ambiguous Instagram/X → needs a person; 5 concurrent requests → 1 publication; repeat = no-op; re-post only after admin discard |
| P3-01..05 | switches/approval gate/dry run (0 requests), pre-flight, quota & switch-off deferral without consuming attempts, credential protection and key rotation, OAuth flows with single-use state |
**Limit:** the fake models the documented behaviour; real-API conformance is established with `tools/publish_smoke_test.py` on test accounts.


## Clip when finished (`backend/tests/test_07_pending.py`)
| ID | Proves |
|---|---|
| PEND-01 | timecode resolution: Out inclusive, "until the end", recordings that cross midnight, and every bad input refused with a reason |
| PEND-02 | request validation (finished recording refused, missing/garbage Out, bad format, unknown recording) and roles (approvers cannot request) |
| PEND-03 | full life: stays waiting and makes nothing while the recording is still growing; once complete it becomes an export of exactly the requested frames; the same range asked from the editor is recognised as a duplicate of it; never made twice |
| PEND-04 | cancel rules (own request / administrator only), cancelled requests are never made, others' requests hidden by default |
| PEND-05 | failures give a reason and make no export: In outside the recording, request too old, requester deactivated |
| PEND-06 | three passes at the same moment make one export and one audit entry |


## Joining pieces (`test_08_pieces.py`)
Pure joining rules; two pieces become one validated clip (80 frames); the same pieces are recognised as a duplicate, a different order is a different clip; three pieces from two recordings **in non-chronological order are frame-exact** (MD5 of every frame against the sources); refusals name the piece (different frame rate, unfinished recording, piece crossing a missing chunk, too many pieces, Out before In).

## Live capture and instant clips (`test_09_live_capture.py`, `test_10_live_clips.py`)
* Real FFmpeg follows a file **while a test writes it**; every frame of the capture is counted once; clips cut from the capture are checked frame by frame against numbers painted into the picture, in both capture modes (original-picture copy, re-encode); open-GOP streams are detected (copy mode would silently lose frames, so `auto` re-encodes).
* End to end through the API and worker: a preview part exists **before the recording ends**; an instant clip of 50 frames is exactly frames 60-109; Out beyond the capture is refused; a finished recording is refused; when the recording ends, the same frames are re-cut from the original and linked, once; viewers cannot read anything but finished parts.

## No-Docker web serving (`test_11_serving.py`)
Screens, SPA routes, immutable asset caching, page security policy, no file outside the screens folder is ever served, API routes win, unknown API paths are a JSON 404.

## Instant clip with a future Out (`test_12_instant_future_out.py`)
A recording is written in real time; an instant clip is requested with an Out that is not yet written. It stays waiting, is created by the live capture before the recording ends, has exactly the requested frames (decoded and compared with the numbers painted into the picture), **even frame timing** (no frame held or skipped where capture parts join), a valid edge check, and later receives its final-quality version. An instant clip without an Out is refused; an Out that never arrives waits for a possible next chunk and gives up with a reason.
