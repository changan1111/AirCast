# Production-readiness checklist (Phase 1)

Do **not** declare Phase 1 production-ready until every box has evidence. "Suite" = automated tests on synthetic media; "Real" = must be done on your recordings/server.

## A. Media correctness
- [ ] Phase 0 report is GO or CONDITIONAL GO with the conditions closed (Real)
- [ ] Settings applied from Phase 0 (`PHASE0_TO_PHASE1.md`) (Real)
- [x] Every exported frame equals the selected source frame, begin/middle/end, input and decode modes (Suite T04)
- [x] First/last exported frame verified against an independent decode (Suite T05)
- [ ] Same on 3+ real chunks incl. one 1080i and one with non-zero start TC; 29.97 DF if used (Real)
- [x] Clip across two continuous chunks; refusal across missing chunk (Suite T04, T04b)
- [ ] Clip across a real chunk boundary: no frame loss/duplication, no audio click (Real, manual)
- [ ] 16:9 and 9:16 outputs played back and approved by the social team (crop, colours, lip-sync) (Real)
- [ ] Output accepted by each target platform's upload (Phase 3)

## B. Reliability
- [x] Worker SIGKILL mid-export recovers automatically; one output, no partial files (Suite T11)
- [x] Stale-lease recovery; exclusive claim under concurrency; duplicate prevention (Suite T12, T-DUP)
- [x] NAS outage: indexer does not mark files missing; export retries and completes (Suite T10, T10b)
- [x] Storage exhaustion handled (Suite T19)
- [ ] Server reboot with Docker restart policy: all services return without manual action (Real)
- [ ] 3 editors concurrently on the real NAS while the recorder is writing; measured safe concurrency (Real)
- [ ] 24-hour soak with real chunk rotation: indexer accepts each chunk, proxies built, no leaks (Real)
- [ ] Backup and **restore drill** performed once (Real)

## C. Security
- [x] Unauthenticated 401 on every route; role checks; CSRF; login throttle; session revocation (Suite T18)
- [x] Audit trail complete and append-only (Suite T20)
- [x] Originals unchanged (Suite T17)
- [ ] NAS mounted read-only on the host AND share permission read-only (Real)
- [ ] TLS certificate trusted by all editor machines; HTTP→HTTPS verified (Real)
- [ ] No published ports other than 80/443 (`docker compose ps`, `ss -tlnp`) (Real)
- [ ] Default/temporary passwords changed; `.env` mode 600; DB password unique (Real)
- [ ] Dependency and container image scan; independent security review (Real)

## D. Operations
- [ ] Monitoring/alerting on: NAS red, disk low, no worker heartbeat, failed jobs (Admin page exists; external alerting not built)
- [ ] Runbook: who restarts what, who handles NAS outages
- [ ] Retention values agreed with the newsroom (`EXPORT_RETENTION_DAYS`, proxy disk budget)
- [ ] Editor training; keyboard shortcuts sheet

## D2. Phase 2 (formats, thumbnails, approval, branding)
- [x] Crop position exact and not stretched (Suite P2-01)
- [x] Thumbnail pick/upload safe (Suite P2-02); approval workflow and four-eyes (Suite P2-03)
- [x] Branding validated, optional, frame-accurate (Suite P2-04..06)
- [ ] Social team approves the real template designs (logo size, lower-third colours/position, safe areas for Reels/Shorts) on real footage (Real)
- [ ] Tamil lower-third text proof-read by the newsroom for typical headlines, long names and mixed Tamil/English (Real)
- [ ] Real intro/outro assets uploaded and checked on a phone for both formats (Real)
- [ ] Editors rehearse the review flow; approvers confirmed (who holds the `approver` role) (Real)
- [ ] Browser test of the crop overlay drag, live 9:16 preview and thumbnail-from-frame on Chrome/Edge/Firefox (Real)

## D3. Phase 3 (publishing)
- [x] Duplicate-publication guards, resume, reconciliation, ambiguity handling (Suite T14-T16)
- [x] Token refresh/rotation/reconnect; credentials encrypted; switches default OFF (Suite T15, P3-01, P3-04)
- [ ] Platform access obtained: YouTube OAuth client (Production or Internal), Meta App Review (pages_manage_posts, instagram_content_publish), X plan with posting + media (`docs/api_readiness_phase3.json`) (Real)
- [ ] `tools/publish_smoke_test.py` passed on a TEST account/private upload for EACH platform, output kept (Real)
- [ ] Re-checked current limits for Reels length, YouTube quota bucket, X plan; adjusted in Admin → Publishing (Real)
- [ ] `AIRCAST_TOKEN_ENC_KEY` backed up separately from the database; restore drill includes re-connecting accounts (Real)
- [ ] OAuth redirect domain with valid HTTPS certificate trusted in browsers (Real)
- [ ] Runbook rehearsed: needs-attention resolution, reconnect, quota wait, kill switch (Real)
- [ ] Social team signs off the exact metadata mapping per platform on real posts (Real)

## E. Known gaps carried to later phases
Scheduling, first comments, playlists, analytics, email/chat alerts, crop animation/keyframes and AI tracking, user self-service, SSO/MFA, external alerting, growing-file clipping, automatic recording discovery beyond the NAS folder scan.

## D4. Clip when finished
- [x] Waiting clips make nothing while the recording grows, then one verified export; no duplicates under concurrent passes (Suite PEND-03, PEND-06)
- [ ] On a real recording: request a clip whose Out is in the future and confirm it is made after the recorder closes the file and the proxy is verified (Real)
- [ ] Confirm `AIRCAST_PENDING_MAX_WAIT_MINUTES` (default 360) is longer than your longest recording plus indexing time (Real)
- [ ] A clip that continues into the next chunk: confirm it waits for that chunk, then joins both (Real)

## D5. Joining pieces
- [x] Joined clips are frame-exact in the given order, across recordings (Suite, test_08)
- [ ] Join two pieces from your real recordings and watch the cut points (Real)

## D6. Live preview and instant clips (verify on YOUR recorder before relying on it)
- [x] Capture follows a growing file sequentially; clips from it are frame-exact on synthetic MPEG-2 in copy and re-encode modes (Suite)
- [ ] Run `tools/live_probe` on a real broadcast and confirm the capture keeps up (frames captured == frames in the finished file) (Real)
- [ ] Make an instant clip during a real recording, wait for the final version, and compare the two clip frame by frame (Real)
- [ ] Copy mode needs disk about the size of the recording: confirm free space, or set `AIRCAST_LIVE_CAPTURE_MODE=transcode` (Real)
- [ ] Decide whether provisional clips may be approved for publishing, or only their final-quality versions (policy; both are shown with a "provisional" mark)

## D7. Running without Docker (Mac / Windows)
- [x] The API serves the screens; migrations 001-006 apply to a fresh database; API, worker and indexer start with the script commands (smoke test on Linux)
- [ ] `mac/setup_mac.sh` on a real Mac, or `windows\setup_windows.bat` on a real Windows PC (these scripts have never been run by the authors on those systems)
- [ ] Check the lower-third preview in Admin > Branding: the font paths in the settings file are the usual system locations

## D8. One-click installers
- [x] All PowerShell scripts parse; the installer's own logic (NAS path substitution, password rule, user-name rule) runs correctly under PowerShell 7; Mac scripts pass shellcheck; NAS paths with spaces, quotes, `$` and `&` survive into the settings file (Suite/Linux)
- [ ] `Install_AirCast_Windows.bat` on a clean Windows 10/11 PC end to end, including the silent PostgreSQL install with the generated password (Real)
- [ ] `Install_AirCast_Mac.command` on a clean Mac (Apple Silicon and Intel if you have both) (Real)
- [ ] After a restart of the PC/Mac, AirCast is up again without anyone logging in manually where automatic sign-in is configured (Real)

## D9. Instant clip with a future Out
- [x] Waits while Out is not yet captured; created by the capture itself while the recording is still being written; frames exact and evenly timed; an Out that never comes is given up on after `AIRCAST_PENDING_MAX_WAIT_MINUTES` (Suite, test_12)
- [ ] With your real recorder: request Out 30 seconds ahead and confirm the clip appears about when the capture passes it (Real)
- [x] Your own source tree stays unlicensed; the production key is injected only into the customer zip; a package built without a key is refused (checked)
- [ ] Build a customer package with your real production key and confirm a fresh install shows "unlicensed" until a licence is pasted (Real)

## D11. Live markers
- [x] Add / list / delete, roles (only editors write, anyone signed in reads), note trimming and length limits, own-or-admin delete, never blocked by an expired licence (Suite, test_14)
