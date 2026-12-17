# Database schema (migrations/001_init.sql)

PostgreSQL 16. Applied with `python -m app.cli migrate` (idempotent, recorded in `schema_migrations`).

| Table | Purpose | Key points |
|---|---|---|
| `users` | Accounts | `roles` (list, source of truth) and `role` (the highest of them, kept in sync by a trigger): admin/editor/approver; `is_active`; `must_change_password`; usernames lower-case |
| `sessions` | Server-side sessions | stores **sha256 of the token**, CSRF token, absolute `expires_at`, idle via `last_seen_at`, `revoked_at` |
| `login_attempts` | Throttling | per username and per IP failure counts in a window |
| `audit_log` | Append-only trail | triggers reject UPDATE/DELETE/TRUNCATE; user, action, target, JSON detail, IP |
| `recordings` | NAS files | `rel_path` unique, `state` (UNSTABLE/COMPLETE/INVALID/INCOMPLETE_SUSPECT/MISSING), reasons, `generation`, probe metadata, exact `n_frames` + `n_frames_source`, `tc_start_frames`, proxy status/path |
| `recording_events` | Why a file was held/accepted/rejected | one row per decision; also CHANGED, MISSING, FRAME_COUNT_CORRECTED, PROXY_READY |
| `jobs` | Queue | `proxy` / `export`; priority; heartbeat; attempts; `dedupe_key` with **partial unique index on active states** |
| `exports` | Clip requests/results | absolute In/Out frames, preset, crop, segment plan (recording id + generation + local In + frames), `dedupe_key`, validation JSON, output path/size |
| `pending_clips` | Clips requested while a recording is still being written | recording, In/Out timecodes (text, resolved to frames only after the recording is complete) or `until_end`, preset, crop, state `waiting/created/failed/cancelled`, message, resulting `export_id` (migration 004) |
| `workers` | Heartbeats | admin status |
| `system_state` | Small key/values | NAS status, indexer last scan, scan request flag |

Important indexes: `jobs_claim (priority,id) WHERE state='queued'`, `jobs_dedupe_active` (unique), `recordings_series (series_key, recorded_at)`, `exports_dedupe`.

Retention: exports older than `EXPORT_RETENTION_DAYS` are deleted from disk and marked `expired`; metadata and audit rows are kept.
Backups: `tools/backup_db.sh` (pg_dump). Recordings live on the NAS; proxies and exports are re-creatable.


## Phase 2 (migrations/002_phase2.sql)
| Table / columns | Purpose |
|---|---|
| `branding_assets` | uploaded logo / intro / outro: local path (never exposed), sha256, size, raster, duration, audio flag, soft delete |
| `branding_templates` | named, versioned `config` JSON (logo, intro/outro per format, lower-third style); `is_default` only pre-selects in the UI |
| `exports.title`, `description` | post metadata (title ≤ 100, description ≤ 5000) |
| `exports.branding_template_id`, `branding` (JSON), `lower_third_text` | chosen template and the **frozen snapshot** used for the render |
| `exports.main_start_frame`, `total_frames` | where the clip starts inside the output (after intro) and the output length |
| `exports.thumbnail_*` | current thumbnail path/source (`auto`/`frame`/`upload`)/frame and the 5 candidates |
| `exports.review_state`, `review_checklist`, `submitted_*`, `reviewed_*`, `review_note` | approval workflow |


## Phase 3 (migrations/003_phase3.sql)
| Table | Purpose |
|---|---|
| `publishing_platforms` | per-platform `mode` (off/dry_run/live, default off) and editable limits/defaults; master switch in `system_state['publishing']` |
| `platform_accounts` | channel/page/user, **encrypted** credentials (`credentials_enc`), expiry, `credential_status` (ok/expiring/reauth_required/revoked), per-account defaults |
| `oauth_states` | single-use, 15-minute connect states (PKCE verifier; Meta page choices encrypted) |
| `publication_metrics` | one row per reading of a post's views/likes/comments/shares (1.10); view `publication_latest_metrics` gives the newest per post |
| `publications` | one row per attempt to publish an export to an account: state machine, exact `metadata` sent, `state_data` receipts (no secrets), external id/URL, error class, warnings. **Unique partial index `publications_live`** = duplicate guard |
| `jobs.type` | now also `publish` |


## Added after Phase 3
* `exports.pieces` (jsonb, migration 005): for a clip joined from several In/Out pieces, one entry per piece (recording, frames, timecodes); NULL for an ordinary single-range clip. The joined plan itself is in `exports.segments`.
* `exports.source_kind` (`file` | `live`), `exports.provisional`, `exports.superseded_by` (migration 006): an instant clip is cut from the live capture (`live`, provisional) and, when the recording is finished, AirCast re-cuts the same frames from the original and links it here.
* `jobs.type` also allows `livepreview` (migration 006): one long-running capture job per recording that is being written.
