# AirCast architecture (Phase 1, v1.0.0-phase1)

## 1. Assessment
| Requirement | Phase 1 position |
|---|---|
| OBS not required, no extra hardware, no second recorder | Honoured: AirCast only reads existing MXF files from the NAS (mounted read-only). |
| NAS originals read-only | NAS mounted `:ro` in every container; startup refuses to run if the root is writable; code opens originals only for reading; SHA-256 before/after test (T17). |
| FFmpeg is the engine, MP4 output, 16:9 and 9:16 | Implemented. 9:16 uses crop + scale (never stretch); crop position is an API parameter (UI slider arrives in Phase 2). |
| Browser preview | Per-chunk H.264 proxy on local disk, shared by all editors. Export always re-reads the original MXF. |
| 30-minute chunks | Logical timeline across chunks; a clip may span chunks; gaps/overlaps/missing chunks **refuse** the clip. |
| Completed recordings only | Indexer accepts a file only when stable + ffprobe-valid + tail decodes; reasons logged. Growing-file clipping is NOT built (Phase 5, test first). |
| Publishing | Not in Phase 1 (Phase 3). Exports wait for review; nothing is published automatically. |

## 2. System diagram (colour-coded responsibility)
```mermaid
flowchart TB
  subgraph ORANGE["ORANGE - existing newsroom (not modified)"]
    REC[Broadcast chain + recorder] --> NAS[(NAS - MXF recordings)]
  end
  subgraph BLUE["BLUE - editors / newsroom"]
    ED[Browser: library, preview, In/Out, export, review]
  end
  subgraph PURPLE["PURPLE - AirCast (internal server, Docker Compose)"]
    CADDY[Caddy: HTTPS, static UI, security headers] --> API[FastAPI: auth, library, timeline, exports, admin]
    API --> PG[(PostgreSQL: metadata, users, jobs, audit)]
    IDX[Indexer: stable-file rules] --> PG
    WRK[Worker: N FFmpeg job threads] --> PG
    WRK --> DISK[(Local disk: proxies, exports, tmp)]
    API -. serves .-> DISK
  end
  subgraph GREEN["GREEN - external platforms (Phase 3)"]
    YT[YouTube] --- FB[Facebook] --- IG[Instagram] --- X[X]
  end
  NAS -- read-only mount --> IDX
  NAS -- read-only mount --> WRK
  ED -- HTTPS --> CADDY
```

## 3. Data flow
```mermaid
sequenceDiagram
  participant N as NAS (ro)
  participant I as Indexer
  participant D as PostgreSQL
  participant W as Worker
  participant E as Editor browser
  I->>N: list files, stat (never write)
  I->>D: UNSTABLE until size+mtime unchanged for stable window
  I->>N: ffprobe + tail decode + idet
  I->>D: COMPLETE (+event with reasons), enqueue proxy job
  W->>D: claim job (FOR UPDATE SKIP LOCKED)
  W->>N: decode ORIGINAL -> proxy.mp4.part -> rename (frame count verified, exact count stored)
  E->>D: library, timeline (continuous chunks, gaps flagged)
  E->>W: (via API) export {anchor, In, Out, preset}
  Note over D: plan = segments over chunk timeline; refuse gap/missing chunk; dedupe key; one job
  W->>N: ffmpeg from ORIGINAL(s): input-seek + frame trim, bwdif if interlaced, concat across chunks
  W->>W: validate (frames, size, A/V length) + first/last frame vs proxy (independent decode)
  W->>D: export READY (atomic rename), audit event
  E->>D: preview, download (audit event)
```

## 4. Key design decisions (each backed by a test)
1. **Integer frames everywhere.** Edit points are absolute timecode-space frames; fps is rational; drop-frame is only a label (`media/timecode.py`, mirrored in `frontend/src/timecode.ts`, same vectors).
2. **Frame-exact method.** Seek on input a few frames before In, trim by frame count in the filter graph, trim audio by sample count (T04: every exported frame MD5-identical to the source).
3. **Deinterlace once, early.** `bwdif=send_frame` (frame-rate preserving) before trim/scale/crop, only when idet says interlaced; frames marked progressive after.
4. **Proxy != export source.** Proxy is for viewing; its full decode also gives the exact frame count that timeline continuity depends on, so exports wait for `n_frames_source = decoded`.
5. **No silent partial clips.** `plan_clip` raises on gap, overlap, missing chunk, unverifiable continuity, end of data.
6. **Completion is evidence-based.** Observed-unchanged time on the indexer's own clock (immune to NAS clock skew) + ffprobe + tail decode; a file that changes after acceptance bumps `generation`, invalidates its proxy and blocks exports of the old state.
7. **Queue in PostgreSQL.** `SKIP LOCKED` claim, heartbeat, lease-based recovery, restart recovery, unique active `dedupe_key` per job, advisory lock per clip for check-then-insert atomicity.
8. **Crash safety.** FFmpeg writes `tmp/*.part`; rename only after validation; orphaned `.part` removed at worker start.
9. **Back-pressure.** `MAX_CONCURRENT_FFMPEG` threads in one worker container; disk-space floor refuses and defers work.

## 5. Components and justification
| Component | Why | Not used |
|---|---|---|
| FastAPI (sync endpoints) + psycopg3 pool | Simple, explicit SQL, 3 editors | ORM (no benefit), async DB (no benefit) |
| PostgreSQL | Metadata + queue + audit in one transactional store | Redis/Celery/RabbitMQ (extra moving parts) |
| FFmpeg/FFprobe | Only practical MXF reader; method validated in Phase 0 | OBS, vendor SDKs |
| React + TypeScript + Vite (no UI library) | Frame-accurate editor needs custom components; small bundle | Component frameworks |
| argon2-cffi | Argon2id password hashing | bcrypt/sha |
| Docker Compose + Caddy | One-command internal deployment, automatic internal TLS | Kubernetes |
| tini | Correct signal handling / zombie reaping for FFmpeg children | - |

## 6. Failure behaviour
| Failure | Behaviour |
|---|---|
| NAS unreachable (indexer) | Nothing marked missing; NAS status red; resumes automatically. |
| NAS unreachable (export) | Job requeued with backoff (3 attempts), error shown; completes after reconnect. |
| Worker killed / host reboot | Orphaned job recovered at worker start (host prefix) or by lease expiry; output only appears after validation. |
| Disk below floor | New exports refused (507); running/queued jobs requeued, not failed. |
| Source changed after indexing | Export fails with a clear reason; indexer re-validates the new generation. |
| Output validation fails | Export marked failed with details; partial file deleted. |
| Duplicate request | Same export returned; one job. |


---
# Phase 2 additions (v1.1.0)

## Social formats, preview and approval (master prompt steps 4-6)
```mermaid
flowchart LR
  A[Editor: In/Out + format + crop position + optional branding + title] --> B[API: plan segments, freeze branding snapshot, dedupe]
  B --> C[Worker: FFmpeg from ORIGINAL<br/>deinterlace → trim → crop/scale → logo → lower-third → concat intro/outro]
  C --> D[Validation: frames incl. intro/outro, size, A/V, clip edge frames vs proxy]
  D --> E[Thumbnail candidates x5 + default]
  E --> F[Editor: watch MP4, pick/upload thumbnail, title + description, checklist, submit]
  F --> G{Approver / admin<br/>not the submitter}
  G -- approve --> H[approved: ready for Phase 3 publishing]
  G -- reject + reason --> F
  F -. any edit after submit/approve .-> F
```
* **Movable crop.** `crop_pos` 0..1 selects the horizontal position of a `trunc(ih*9/16/2)*2`-wide window (never a stretch). The editor shows a draggable frame on the video and a live 9:16 canvas preview; the position is stored with the export. Verified against an independent crop of the source (P2-01). AI subject tracking remains a future enhancement.
* **Thumbnails.** After an export is ready the worker extracts 5 candidate frames from the clip portion (never intro/outro) and sets one as default. The editor can pick any exported frame (exact, by accurate seek), choose a candidate, or upload an image (validated, EXIF dropped, cover-cropped to 1280×720 / 720×1280, ≤ 2 MB JPEG).
* **Review and approval.** `draft → submitted → approved | rejected`. Submit needs a title, a thumbnail and the editor's checklist (audio/video, thumbnail, title, and crop for 9:16). Only `approver`/`admin` can decide, never on their own submission. Any change to title, description or thumbnail after submission voids it (audited). Phase 3 will publish only `approved` exports.

## Optional branding
Never mandatory: an export with no template is the Phase 1 pipeline unchanged.
| Element | How |
|---|---|
| Logo | PNG (alpha) overlay, position/width/margin/opacity from the template; applied to the clip only |
| Lower-third | Rendered server-side as RGBA PNG with **Pillow + raqm** (Noto Sans / Noto Sans Tamil, per-script runs), faded in/out, overlaid at a set time. FFmpeg `drawtext` was tested on the target build and mis-rendered Tamil vowel signs, so it is not used |
| Intro / outro | Per-format assets (16:9 and 9:16). Normalised to the output raster/rate/audio (padding, 48 kHz stereo, silence if the asset has none); exact frame counts are measured and cached, so the output is validated frame-for-frame |
| Templates | Admin-managed, versioned. An export stores a **frozen snapshot** (asset hashes, style, text), so later template edits never change a past render; the snapshot is part of the duplicate-prevention key |
Safe areas: vertical lower-thirds are lifted above the platform UI zone (`vertical_extra_bottom_pct`).

## Design consequences worth knowing
* Overlays only touch the clip; intro/outro are concatenated around it and the clip's first/last frames are still verified against the proxy at their shifted positions (`main_start_frame`).
* A looped image input is infinite: the logo overlay uses `shortest=1`, otherwise concat with intro/outro never finishes (found by the tests).


---
# Phase 3 additions (v1.2.0): publishing
```mermaid
flowchart LR
  A[Approved export] --> B[API: validate every target<br/>switches, credentials, pre-flight, metadata mapping]
  B --> C[(publications<br/>one live row per export+account)]
  C --> D[Job: publish]
  D --> E{Worker: execute}
  E -->|dry_run| F[record only]
  E -->|live| G[Adapter: YouTube / Facebook / Instagram / X<br/>resume from saved receipts, refresh token once]
  G --> H{Outcome}
  H -->|ok| I[published + URL]
  H -->|network/5xx| J[retry with backoff, resume]
  H -->|quota/rate/switch off| K[waiting, no attempt consumed]
  H -->|token refused| L[failed + account needs reconnecting]
  H -->|platform rejects| M[failed, reason shown]
  H -->|outcome unknowable| N[Needs a person]
```
* **Adapters** are independent classes behind one interface (`preflight`, `build_metadata`, `test_connection`, `publish`); each platform keeps its own limits and defaults (editable in Admin) and its own failure semantics.
* **Receipts before risk.** Every id that proves progress is persisted at once; every retry asks the platform first. See PUBLISHING.md §4.
* **Credentials.** Fernet-encrypted JSON per account, key from the environment; single-use refresh tokens refreshed under a row lock.
* **Network access.** The API and worker containers now need outbound HTTPS to the platform hosts (googleapis.com, accounts.google.com, oauth2.googleapis.com, graph.facebook.com, rupload.facebook.com, facebook.com, api.x.com, x.com). Nothing else is new.
