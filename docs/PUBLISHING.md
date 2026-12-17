# Publishing (Phase 3)

Approved exports are published to YouTube, Facebook Reels, Instagram Reels and X through each platform's **official API**. A person must approve first (Phase 2); only the social team (`approver`) or an administrator can publish; **everything is OFF until an administrator switches it on.**

## 1. How it is controlled
| Switch | Where | Effect |
|---|---|---|
| Master switch | Admin → Publishing | Off by default. Off = nothing is sent; queued work waits and resumes when switched on |
| Platform mode | per platform | `off` / `dry_run` (all checks run, **nothing is sent**, shows exactly what would be sent) / `live` |
| Account enabled | per account | disable one channel/page without touching the others |
| Approval | export | only `approved` exports; any later edit voids approval and blocks publishing |

Go-live order (do not skip): connect the account → *Test* → mode `dry_run` and rehearse with real exports → `tools/publish_smoke_test.py` on a **test account / YouTube private** → mode `live` for that one platform → next platform.

## 2. What each platform needs (verified 2026-12-11 against the official documentation)
Rules change often. All limits below can be changed by an administrator in Admin → Publishing without a code change. Items marked **(verify)** were not confirmed in the primary documentation and must be checked before go-live.

### YouTube (Data API v3, `videos.insert` resumable upload)
* **Changes in late 2026 that affect us** (YouTube API revision history): since **2 Nov 2026** uploads from *unaudited* API projects are **no longer forced to private**, and a video with no privacy value **defaults to public**. AirCast therefore **always sends `privacyStatus` explicitly** (default `private`; the approver chooses per publish; a confirmation appears for `public`). `paidProductPlacementDetails.hasPaidProductPlacement` no longer defaults to false, and `selfDeclaredMadeForKids` is required: both are sent explicitly (configurable). `videos.insert` has its **own quota bucket** since June 2026 (default about 100 uploads/day **(verify in Google Cloud console)**). `thumbnails.set` accepts files up to 50 MB; for Shorts it works only after processing: AirCast treats a thumbnail failure as a warning, never as a failed publish.
* Needs: a Google Cloud project with YouTube Data API v3, an OAuth client (web), and the newsroom's channel owner to authorise once. Scopes: `youtube.upload`, `youtube.readonly` (connection test). **Consent screen must be "In production"**; in "Testing" mode Google expires refresh tokens after about 7 days **(verify)**. `youtube.upload` is a sensitive scope: unless your organisation uses Google Workspace and marks the app *Internal*, Google's app verification may be required **(verify)**.
* Shorts: vertical video up to about 3 minutes is treated as a Short **(verify)**.

### Facebook Page Reels (Graph API `video_reels`)
* Flow: `upload_phase=start` → upload to `rupload.facebook.com` → `finish` with `video_state=PUBLISHED`; status polled until published. 9:16, minimum 540×960, **30 API-published Reels per Page per 24 h**.
* Permissions (App Review, Advanced Access for production use): `pages_show_list`, `pages_read_engagement`, `pages_manage_posts` plus a Page access token for a user who can post as the Page. Graph version configurable (`AIRCAST_GRAPH_VERSION`, default `v25.0`).
* Length limits for Reels have changed repeatedly: default `reel_max_seconds` 90 **(verify)**.

### Instagram Reels (Graph API content publishing)
* Needs an Instagram **professional** account linked to a Facebook Page. Flow: create container (`media_type=REELS`, `upload_type=resumable`) → upload to `rupload.facebook.com/ig-api-upload/{version}/{container}` → poll `status_code` until `FINISHED` → `media_publish`. **Containers expire after 24 h.** Resumable upload requires the app to use **Facebook Login for Business**.
* Permissions: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement` (App Review).
* The cover image is a frame of the video (`thumb_offset`): an *uploaded* thumbnail cannot be used on Instagram (AirCast warns).

### X (API v2)
* Flow: `POST /2/media/upload/initialize` → `/{id}/append` segments (≤ 5 MB; AirCast uses 4 MB) → `/{id}/finalize` → poll status → `POST /2/tweets` with the media id. The command-style `INIT/APPEND/FINALIZE` on `/2/media/upload` is the older protocol and is not used.
* Needs a developer app, OAuth 2.0 user context with `tweet.read tweet.write users.read media.write offline.access` **(verify exact scope names in your app)**, and an API access plan that includes posting with media: **confirm the plan and cost before relying on it**. Refresh tokens are **single-use and rotate**: AirCast refreshes under a database lock and stores the new one immediately.
* Post text = the export title (≤ 280; longer text needs Premium). Optionally include the first line of the description (`include_description`).

## 3. Connecting accounts
Environment (`.env`): `AIRCAST_TOKEN_ENC_KEY` (generate: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`; **back it up separately from the database**, without it stored tokens are unreadable), `AIRCAST_PUBLIC_BASE_URL`, `AIRCAST_GOOGLE_CLIENT_ID/SECRET`, `AIRCAST_X_CLIENT_ID/SECRET`, `AIRCAST_META_APP_ID/SECRET`.
Redirect URIs to register (shown in Admin → Publishing): `{PUBLIC_BASE_URL}/api/admin/publishing/oauth/{youtube|x|meta}/callback`.
* **Google requires a redirect domain with a public top-level domain over HTTPS** (a `.local` name or bare IP is refused). Use a real name such as `aircast.yourcompany.in` resolved by your internal DNS to the internal server; it does not need to be reachable from the internet. Same practical advice for Meta and X.
* If the browser flow is impossible, paste tokens: Admin → Publishing → *Add an account by pasting tokens* (stored encrypted). Tokens obtained this way for YouTube/X should include a refresh token.
* Meta: after consent you choose the Facebook Page; its linked Instagram account is connected with it. Page tokens obtained through a long-lived user token do not expire; AirCast marks accounts **expiring/needs reconnecting** and shows it in the Admin status and on the publish panel.

## 4. How duplicate posts are prevented
1. Database rule: one live publication per (export, account); a second request returns the existing one.
2. Every receipt (YouTube session/video id, Facebook video id, Instagram container/media id, X media/tweet id) is saved the moment it exists; **a retry first asks the platform what already happened** (YouTube upload-session status, Facebook video status, Instagram container status, X media status) and continues.
3. If the outcome of the irreversible step cannot be established (X post request failed on the network; Instagram reel cannot be matched uniquely) the publication becomes **Needs a person**. AirCast never retries it by itself. An administrator checks the platform and chooses *mark as published (enter URL)*, *retry anyway* (explicit confirmation) or *discard*.
4. Re-posting something already published is only possible after an administrator discards the earlier publication (e.g. the post was deleted on the platform).

## 5. Failure handling
| Situation | Behaviour |
|---|---|
| Network/5xx | retried automatically with backoff (up to 6 attempts), resuming from saved progress |
| Quota / rate limit | `Waiting` with the next-try time; no attempt consumed; resumes automatically (48 h limit) |
| Access token expired | refreshed automatically (once); if the platform refuses, account → **needs reconnecting**, publication fails with a clear message, new publishes to that account are blocked until an admin reconnects; then *Retry* resumes |
| Platform rejects the content | `Failed` with the platform's reason; no blind retry; fix and *Retry* |
| Administrator switches publishing off | queued work waits; running upload finishes its current request, then waits |
| Server restart / crash | job recovered; resumes (see above); a crash right after the X post request becomes *Needs a person* |

## 6. Not included (by design, later)
Scheduling, first comments, YouTube playlists/captions, per-platform analytics, per-user platform permissions, email/chat alerts (in-app status only; Phase 4), TikTok.

## 7. Evidence status
The automated suite proves AirCast's own logic against a **fake** of the four platforms. It does **not** prove conformance with the live APIs. Before go-live run `tools/publish_smoke_test.py` for each platform and keep the output. Corrections to earlier guidance: the Phase 0 checklist said unaudited YouTube projects can only upload private videos and that ~6 uploads/day were possible; both statements are outdated as of the dates above.
