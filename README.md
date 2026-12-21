# ClipCast - Clip • Reframe • Publish (Phases 1-3: clipping, social formats, publishing)

Browser-based tool for a newsroom editor to pick an **existing** broadcast recording (MXF on the NAS), mark In/Out, export a social-ready **16:9 or 9:16 MP4**, preview and download it. No OBS, no extra capture hardware, no second recorder, NAS originals strictly read-only. Phase 2 added the movable 9:16 crop, thumbnails, title/description, an approval step and optional branding. **Phase 3 adds publishing** of approved clips to YouTube, Facebook Reels, Instagram Reels and X through their official APIs, with administrator switches (everything OFF by default), dry-run, resume and duplicate protection.

**Status:** Phases 1-3 code complete and tested on synthetic media and on a FAKE of the four platform APIs (see `acceptance/ACCEPTANCE_REPORT.md`). **Not production-ready**: it still needs the real-media, real-NAS and security steps in `docs/PRODUCTION_READINESS.md`, and its provisional settings must come from your Phase 0 report (`docs/PHASE0_TO_PHASE1.md`).

## 1.12.0-dev
* **Metrics tab** on the Recordings page (next to *Logs*). One row per recording: **original size**, **index start** (the indexer first saw the file) and **index end** (it passed its checks), how long indexing took (split into *settle* = waiting for the file to stop changing and *checks* = ffprobe and tail decode), **proxy start** and **proxy end**, how long the preview waited in the queue, how long it took to build, its speed in x real time, and the **proxy size** with its percentage of the original. Search by file name; filters *All / Problems / No preview yet / In progress*; periods *24 hours / 7 days / 30 days*; **Download CSV** for Excel.
* A summary above the table gives averages and the slowest 1 in 20 for index time, queue wait and build time, total original and preview size, failures, plus *Day by day* and *By build method* (single / parallel / live capture) so a week of numbers shows whether the bottleneck is waiting, building or file size.
* The numbers are kept in their own tables, so they **stay after a recording leaves the 3-day index**. They are deleted after `AIRCAST_METRICS_KEEP_DAYS` (default 30; 0 = keep forever). Recordings and previews that already exist when this is installed are filled in from older data (marked with "≈"; their start times are approximate and preview sizes are read from the files).
* Upgrade: copy the files, run the migrations (adds `018_metrics.sql`), rebuild the frontend, restart the **indexer, worker and API**. Only recordings indexed after the restart get exact index start times. New tests: `tests/test_23_metrics.py` (needs PostgreSQL like the others; not run in this delivery).

## 1.11.0-dev
* **One clear status for every export:** *Draft (preparing)*, *In review (yet to approve)*, *Approved (yet to publish)*, *Published* and *Rejected* (plus *Failed*). *Published* means at least one **live** post went out; a dry run does not count. The Exports page has a button for each status with its count (and `?status=failed` style links work).
* **Home** is now the first page (`/`): recordings today, clips waiting for review, posts scheduled for today, failures needing attention. Each box links to the right page. **Recordings** moved to `/recordings`.
* **Red count on Exports** for editors: their own clips that were rejected and their exports that failed. *Dismiss* on a card clears one; retrying, or fixing and resubmitting, clears it by itself.
* **Published badge** on the Approved tab of Review (with the platforms), and *Yet to publish / Published* buttons there.
* **Title and description templates:** saved text per platform (hashtags, sign-off lines), added with one click in *Title and description* and in a **Text for this platform** box under each ticked account when publishing. Any language, Tamil included. Anyone can add; the maker or an admin can change or delete.
* **Calendar:** drag a scheduled post to another day (same time of day); *Move…* does the same with a date picker. Admins and approvers only.
* Upgrade: copy the files, run the migrations (adds `015_workflow.sql`), rebuild the frontend, restart. New tests: `tests/test_18_workflow.py`.

## 1.10.0-dev
* **Several roles per person.** A user can now be admin + editor, approver + editor, and so on (Admin → Users: tick the roles). The command line takes a list: `create-user john admin,editor`. Permissions are the union of the roles. The old single `role` field is still accepted and still shows the person's highest role.
* **Scheduled publishing.** When publishing an approved clip choose *Schedule for* and a date and time (your computer's time zone). The post goes out by itself at that time. Until then it can be moved (*Reschedule*), sent at once (*Publish now*) or cancelled. If the clip is edited after approval, its scheduled posts are cancelled straight away. If AirCast was not running at the scheduled time, the post is **not** sent late without asking (limit `AIRCAST_SCHEDULE_LATE_GRACE_MIN`, default 60 minutes): it shows as failed with a *Post now* button. A clip with a waiting post is never deleted by the automatic clean-up.
* **Calendar** page: month view of everything posted or waiting, with a day detail and a "Coming up" list.
* **Performance** page: views, likes, comments and shares read back from YouTube, Facebook, Instagram and X (1 hour, 6 hours, 1 day, 3 days, 1 week, 2 weeks and 30 days after posting). Top clips, best hours to post, per-platform totals and, for admins and approvers, a table of editors (clips made, approved, published, views) and reviewers (how fast they review). Editors see only their own clips. See `docs/SCHEDULING_AND_ANALYTICS.md`.
* **Monitor** page (admins and approvers): worker running?, publishing switch, scheduled / waiting / failed counts, account health (reconnect needed, expiring), 24-hour platform limits, 7-day success rate and failure causes, posts that need a person, and plain-language alerts. A red or amber number appears next to *Monitor* in the menu when something needs attention.
* Upgrade: copy the files, run the migrations (adds `013_multi_roles.sql` and `014_schedule_metrics.sql`), rebuild the frontend, restart. **Facebook and Instagram views** need extra permissions: set `AIRCAST_META_ANALYTICS=true` and reconnect those accounts; until then likes and comments still show and views are marked unavailable. YouTube works without reconnecting. X bills each post read; shorten the reading list for X in Admin → Publishing (`metrics_checkpoints_h`) if cost matters.
* Not yet tested here: the backend test suite (needs PostgreSQL; new tests are in `test_17_schedule_metrics.py`), the frontend build, and the real platform APIs (the readings are checked against a fake of them only). Please run `pytest` and `npm run build`, then try one scheduled post and one reading on each platform in dry-run/test accounts.

## 1.9.1-dev
* **Previews are built where they are needed.** Recordings from the last `AIRCAST_PROXY_AUTO_DAYS` days (default 2) get their preview automatically, newest first. Older recordings get theirs the moment an editor opens them (it jumps ahead of background work), or a moment after the pointer rests on the row in the Recordings list. A first scan of a large NAS archive no longer queues days of FFmpeg work.
* The editor starts the preview by itself (no "Prepare now" click) and shows progress while it is built. The Recordings list shows "on demand" for recordings without a preview yet.
* **"Preview ready" alert** in the editor: the tab title shows ⏳ while it is built; when done there is a soft chime and a green banner, plus an optional desktop notification (press "Notify me when ready"; needs https or localhost).
* **Automatic clean-up:** a preview not opened for `AIRCAST_PROXY_KEEP_DAYS` days (default 7) is deleted and rebuilt on demand; checked every 10 minutes, and skipped while an export is running. Set it to 0 to keep previews forever, and `AIRCAST_PROXY_AUTO_DAYS=0` to build for every recording as before.
* Upgrade: run the migrations (adds `012_proxy_usage.sql`) and rebuild the frontend. Existing previews are kept; each counts as "used" from its last update.
* Not yet tested here: the backend test suite (needs PostgreSQL). Please run `pytest` on your server.

## 1.9.0-dev
* **New brand: ClipCast.** The new logo replaces the old one everywhere in the web app (header, sign-in page, browser tab icon) and in the optional desktop shell. The app icon is a vector mark (`frontend/public/clipcast-mark.svg`).
* **Redesigned interface** with a light, professional theme: sticky header with icon navigation and a user chip, a split sign-in page, page titles with a one-line explanation, segmented controls (sort and list/thumbnail), refreshed tables, cards, badges and alerts, a clearer timeline in the editor, and a responsive layout for tablets and phones.
* Fixes: the search box placeholder, the thumbnail captions and the pager arrows no longer show raw `\u2026` / `\u00b7` / `\u2039` text; checkboxes inside labels are no longer stretched to full width.
* No API, database or migration changes. Internal names (folders, services, environment variables, `AIRCAST_*`, licence file extension) are unchanged so existing installs keep working. Rebuild the frontend to see the new look: `cd frontend && npm ci && npm run build`.

## 1.8.1-dev
* Customer packages carry the license key inside the program, so deleting or emptying `license_pubkey.txt` no longer switches licensing off.

## What's new in 1.8.0-dev
* **1:1 square export** (1080x1080) with a movable crop.
* **Auto position on faces:** one fixed crop around the largest face near the playhead. It does not follow movement.
* **Suggest moments:** loud points in the preview file. It does not understand speech.
* Offline licensing, shared live markers and the 9:16 safe-zone guide carry over.
* Upgrade: `pip install -r backend/requirements.txt`, run the migrations (adds `010_square.sql`), rebuild the frontend.
* Not yet tested: the running app with these features, face detection, and a real square export.

## What you get
| Area | Features |
|---|---|
| Access | Login (Argon2id), roles admin/editor/approver, server-side sessions, CSRF, login throttling, forced password change |
| Library | Completed recordings only by default; search by name and date; unstable/invalid/incomplete files hidden with the reason available; availability and preview status |
| Indexer | Read-only NAS scan, stable-file detection (observed-unchanged window + ffprobe + tail decode + idet), per-decision event log, NAS-outage safe |
| Preview | H.264 proxy per chunk (local disk, shared by editors), continuous playback across chunk boundaries |
| Editor | Frame-accurate stepping, In/Out markers, manual timecode entry (drop-frame aware), duration display, keyboard shortcuts, chunk-gap warnings |
| Export | From the **original MXF**; 16:9 and 9:16 (centre crop; crop position supported by the API); clips spanning chunks are stitched; missing/overlapping chunks refuse the clip; automatic validation (frame count, A/V length, first/last frame vs independent decode) |
| Jobs | PostgreSQL queue: progress, cancel, retry, duplicate prevention, crash/restart recovery, NAS-outage and disk-full handling |
| Social formats (P2) | Movable 9:16 crop (drag on the video, live vertical preview, slider), never stretched; 16:9 and 9:16 |
| Thumbnail (P2) | 5 automatic candidates, pick any exported frame, or upload an image (validated, cropped to the format) |
| Title/description + approval (P2) | Counters with platform guidance, editor checklist, submit → approver/admin approves or rejects with a reason; edits void the approval; four-eyes |
| Clip when finished | Request a clip while a recording is still being written (timecodes, Out may be "until the recording ends"); AirCast waits for the recording to finish and its proxy to be verified, then makes it from the finished file through the normal checked export. Never cuts from a growing file |
| Join pieces | In the editor, **Add as piece** keeps a range; mark more (in this or another recording of the same frame rate), reorder, then export one clip. Checked frame by frame like any export |
| Live and instant clips | **Live** screen: watch a recording that is still being written (a few seconds behind), and make an **instant clip** from AirCast's own frame-counted capture. It is marked *provisional*; when the recording ends AirCast re-cuts the same frames from the original and links it. The growing original itself is never cut (see docs/GROWING_FILES.md) |
| Instant clip with a future Out | On the **Live** screen tick *Instant* and give an Out that has not been recorded yet: AirCast cuts the clip the moment the live capture passes Out (provisional; final-quality version follows). If the capture cannot do it, the clip is made from the finished file |
| Licensing (optional) | Offline signed licence with expiry, grace period, user limit and install/computer binding; no cloud. Your source tree stays unlicensed; the production key goes only into the customer package. See docs/LICENSING.md |
| Without Docker | **One click:** double-click `Install_AirCast_Windows.bat` or `Install_AirCast_Mac.command`: it asks 3-4 questions (NAS folder, admin login), then installs and starts everything. The `mac/` and `windows/` scripts it uses install and run everything as ordinary programs (see docs/MAC_SETUP.md, docs/WINDOWS_SETUP.md). Not yet run on real Mac/Windows machines |
| Branding (P2, optional) | Admin templates: logo, 16:9 and 9:16 intro/outro, Tamil/English lower-third; preview before use; frozen per export; clip frames unaffected |
| Publishing (P3) | Approver/admin publishes approved exports to YouTube, Facebook Reels, Instagram Reels, X; per-platform mode off/dry-run/live; pre-flight; status, retry, cancel; resume after failures; uncertain outcomes stop for a person; credentials encrypted; OAuth or pasted tokens |
| Admin | System status (NAS, disk, workers, queue), users, jobs, append-only audit log |

## Quick start
See `docs/DEPLOYMENT.md`. In short: `cp .env.example .env`, edit, `docker compose build && docker compose up -d db && docker compose run --rm migrate && docker compose up -d`, create the first admin, open `https://<host>/`.

## Repository layout
```
backend/   FastAPI app (app/), worker, indexer, migrations/, tests/
frontend/  React + TypeScript (Vite) UI, timecode.ts with unit tests, Caddyfile
deploy files: docker-compose.yml, .env.example
acceptance/ run_acceptance.py -> ACCEPTANCE_REPORT.md
tools/     make_synthetic_samples.py, backup_db.sh
docs/      PUBLISHING, BRANDING_GUIDE, ARCHITECTURE, DB_SCHEMA, API, SECURITY, DEPLOYMENT, TEST_STRATEGY, PRODUCTION_READINESS, PHASE0_TO_PHASE1, GAP_ANALYSIS
```

## Settings that matter (all `AIRCAST_*`, see `.env.example`)
`SEEK_MODE`, `MAX_CONCURRENT_FFMPEG`, `STABLE_SECONDS` are **provisional** until set from Phase 0 evidence. `MIN_FREE_GB` protects the disk. `SERIES_REGEX` groups chunk files into one recording stream (default: parent folder).

## Honest limits
* Clips are available only after a chunk closes (up to 30 minutes after air). Clipping the file still being recorded is not done (it was measured unsafe on test files); use **Clip when finished**, which makes the clip automatically once the chunk is closed and verified.
* Chunk stitching relies on timecode continuity. Without timecode a recording stands alone and clips cannot cross files.
* Frame accuracy is proven on synthetic MPEG-2 1080i/29.97 DF files; your codec/recorder needs the Phase 0 run.
* The UI was verified by typecheck, unit tests and a production build; it has **not** been exercised in real browsers in this delivery.
* **Publishing is NOT proven against the real platform APIs** (only against a fake): run `tools/publish_smoke_test.py` per platform on test accounts first. Platform approvals (Google OAuth verification, Meta App Review, X plan) are outside AirCast and may take time. Crop is one fixed position per clip (no keyframes/AI tracking).
* Lower-third and template designs need sign-off by the social team on real footage; Tamil text should be proof-read.
* Phase 2 UI (crop drag, live preview, thumbnail-from-frame) was verified by typecheck/build only, not in real browsers.

## Phases
0 Technical validation → 1 Core clipping → 2 Social formats → **3 Publishing (this)** → 4 Central management → 5 Advanced (growing files, auto discovery, AI reframing, subtitles).

## Stacked 9:16 export (two clips + explanation text)

In the editor choose **Format → 9:16 stacked**. Mark the top clip (A) as usual (In/Out, or several pieces). In the side panel pick the
bottom clip (B) from the recordings library and mark its own In/Out (one range of one recording file). Output is always 1080×1920.

* **Layout**: top clip, a text row, bottom clip. Drag the two bars on the preview to resize the rows (default 34 / 12 / 54 %; the text row can be as slim as 4 %).
* **Editor screen**: both clips are in the left column, each in its own 16:9 player with its own scrub bar and In/Out; all settings are in the right column.
* **Fit / Fill** per clip. Fit shows the whole picture centred over a blurred copy of itself, with an adjustable blur margin (0-20 %) so the blur is visible on every side; Fill crops to the row (drag the picture to position it).
* **Length**: the longer clip sets the length; the shorter one holds its last frame.
* **Sound**: top clip, bottom clip, or both mixed. If the chosen clip is the shorter one the sound goes silent at its end (the editor warns).
* **Text row**: type or paste text; each line of the box is one line on the picture with its own colour (swatches or any colour) and size (S/M/L/XL). Left/centre/right alignment, colour or gradient background. Tamil is shaped like the lower-third, static from the first frame, the block shrinks to fit the row.
* Logo, lower-third and intro/outro of the chosen branding template apply to the whole stacked frame.
* Stored as an ordinary `vertical` export plus `exports.stack` (migration 011), so review, thumbnails and publishing work unchanged.
* The first/last-frame comparison against a single source is skipped for these exports (the picture is a composition of two clips).
* Bottom clip B is limited to one recording file in this version. Its frame rate may differ from A; it is converted to A's rate.

### 16:9 news layout (clip(s) left, text pane right)

Format → **16:9 news: clip(s) left + text pane right** (1920×1080). Choose **One clip** (full height on the left) or **Two clips** (top and
bottom on the left, with their own players and In/Out as in the 9:16 stacked layout). The right-hand pane is the same text editor
(per-line colour and size, alignment, colour or gradient background). Drag the white bars on the preview to set the width of the clip
area (30-80 %) and, with two clips, the height split. With one clip the sound comes from that clip. Stored as an ordinary `landscape`
export plus `exports.stack` (`layout: "side"`), so review, thumbnails and publishing work unchanged.

The same news layout is also available with the **text pane on the left** and the clip(s) on the right (Format → "16:9 news: text pane left + clip(s) right"); everything else works the same.

**Screen layout picker.** The editor's Format dropdown is replaced by radio cards above the player. Each card shows a small drawing of the
layout with its size and what it is for: 16:9 landscape, 9:16 vertical, 1:1 square, 9:16 stacked, and the news layouts (text pane right or
left, one or two clips). Picking a card sets the format and, for the news layouts, one or two clips.
