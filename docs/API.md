# API specification (generated from the code: `python tools/gen_api_doc.py`)

Base path `/api`. JSON in/out. Auth: session cookie `aircast_session` (HttpOnly). Every **non-GET** request must send header `X-CSRF-Token` (value returned by `/api/auth/login` and `/api/auth/me`). Interactive docs at `/api/docs`; full schema in `openapi.json`.

Conventions: frames are **absolute timecode-space integers** (`in_frame` inclusive, `out_frame` exclusive); fps is rational (`fps_num/fps_den`). Errors: `{"detail": "message"}` or `{"detail": {"code": "missing_chunk", "message": "..."}}`.

| Method | Path | Access | Summary |
|---|---|---|---|
| GET | `/api/admin/audit` | admin | Audit Log |
| GET | `/api/admin/branding/assets` | admin | List Assets |
| POST | `/api/admin/branding/assets` | admin | Upload Asset |
| DELETE | `/api/admin/branding/assets/{aid}` | admin | Delete Asset |
| GET | `/api/admin/branding/assets/{aid}/file` | admin | Asset File |
| GET | `/api/admin/branding/templates` | admin | Admin Templates |
| POST | `/api/admin/branding/templates` | admin | Create Template |
| PUT | `/api/admin/branding/templates/{tid}` | admin | Update Template |
| DELETE | `/api/admin/branding/templates/{tid}` | admin | Delete Template |
| POST | `/api/admin/branding/templates/{tid}/preview` | admin | Preview Template |
| GET | `/api/admin/license` | admin | Licence Detail |
| PUT | `/api/admin/license` | admin | Install Licence |
| POST | `/api/admin/publishing/accounts/manual` | admin | Manual Account |
| PATCH | `/api/admin/publishing/accounts/{aid}` | admin | Patch Account |
| DELETE | `/api/admin/publishing/accounts/{aid}` | admin | Delete Account |
| PUT | `/api/admin/publishing/accounts/{aid}/credentials` | admin | Replace Credentials |
| POST | `/api/admin/publishing/accounts/{aid}/test` | admin | Test Account |
| PUT | `/api/admin/publishing/global` | admin | Set Global |
| GET | `/api/admin/publishing/oauth/meta/pending/{state}` | admin | Meta Pending |
| POST | `/api/admin/publishing/oauth/meta/select` | admin | Meta Select |
| GET | `/api/admin/publishing/oauth/{family}/callback` | admin | Oauth Callback |
| POST | `/api/admin/publishing/oauth/{family}/start` | admin | Oauth Start |
| PUT | `/api/admin/publishing/platforms/{platform}` | admin | Set Platform |
| GET | `/api/admin/publishing/state` | admin | Admin State |
| POST | `/api/admin/scan` | admin | Scan Now |
| GET | `/api/admin/status` | admin | Status |
| GET | `/api/admin/users` | admin | List Users |
| POST | `/api/admin/users` | admin | Create User |
| PATCH | `/api/admin/users/{uid}` | admin | Patch User |
| POST | `/api/auth/change-password` | any signed-in user | Change Password |
| POST | `/api/auth/login` | public | Login |
| POST | `/api/auth/logout` | any signed-in user | Logout |
| GET | `/api/auth/me` | any signed-in user | Me |
| GET | `/api/branding/templates` | any signed-in user | List Templates |
| POST | `/api/exports` | admin, editor | Create Export |
| GET | `/api/exports` | any signed-in user | List Exports |
| GET | `/api/exports/{eid}` | any signed-in user | Get Export |
| POST | `/api/exports/{eid}/approve` | any signed-in user | Approve |
| POST | `/api/exports/{eid}/cancel` | admin, editor | Cancel |
| GET | `/api/exports/{eid}/download` | any signed-in user | Export Download |
| GET | `/api/exports/{eid}/media` | any signed-in user | Export Media |
| PATCH | `/api/exports/{eid}/metadata` | any signed-in user | Patch Metadata |
| GET | `/api/exports/{eid}/publications` | any signed-in user | Export Publications |
| POST | `/api/exports/{eid}/publish` | any signed-in user | Publish |
| POST | `/api/exports/{eid}/publish/preview` | any signed-in user | Publish Preview |
| POST | `/api/exports/{eid}/reject` | any signed-in user | Reject |
| POST | `/api/exports/{eid}/retry` | admin, editor | Retry |
| POST | `/api/exports/{eid}/submit` | any signed-in user | Submit |
| GET | `/api/exports/{eid}/thumbnail` | any signed-in user | Get Thumbnail |
| POST | `/api/exports/{eid}/thumbnail/candidate` | any signed-in user | Pick Candidate |
| GET | `/api/exports/{eid}/thumbnail/candidates/{n}` | any signed-in user | Get Candidate |
| POST | `/api/exports/{eid}/thumbnail/frame` | any signed-in user | Pick Frame |
| POST | `/api/exports/{eid}/thumbnail/upload` | any signed-in user | Upload Thumbnail |
| GET | `/api/health` | public | Health |
| GET | `/api/jobs` | any signed-in user | List Jobs |
| POST | `/api/jobs/{jid}/cancel` | admin, editor | Cancel |
| POST | `/api/jobs/{jid}/retry` | admin, editor | Retry |
| GET | `/api/license` | any signed-in user | Licence Summary |
| GET | `/api/live` | any signed-in user | List Live |
| GET | `/api/live/{rid}` | any signed-in user | One |
| POST | `/api/live/{rid}/clips` | admin, editor | Make Clip |
| GET | `/api/live/{rid}/seg/{name}` | any signed-in user | Segment |
| GET | `/api/live/{rid}/tc` | any signed-in user | Tc |
| GET | `/api/markers` | any signed-in user | List Markers |
| POST | `/api/markers` | any signed-in user | Add Marker |
| DELETE | `/api/markers/{mid}` | any signed-in user | Delete Marker |
| POST | `/api/pending-clips` | admin, editor | Create |
| GET | `/api/pending-clips` | any signed-in user | List Pending |
| POST | `/api/pending-clips/{pid}/cancel` | admin, editor | Cancel |
| GET | `/api/publications` | any signed-in user | List Publications |
| GET | `/api/publications/{pid}` | any signed-in user | Get Publication |
| POST | `/api/publications/{pid}/cancel` | any signed-in user | Cancel Publication |
| POST | `/api/publications/{pid}/reschedule` | admin, approver | Move a scheduled post (`{"scheduled_at": ISO time with zone}`) |
| POST | `/api/publications/{pid}/publish-now` | admin, approver | Send a scheduled post now |
| POST | `/api/publications/{pid}/metrics/refresh` | admin, approver | Ask for a new reading of the numbers |
| GET | `/api/publications/{pid}/metrics` | any signed-in user | Readings over time for one post |
| GET | `/api/publishing/calendar` | any signed-in user | Posts between `start` and `end` (max 62 days) |
| GET | `/api/analytics/summary` | any signed-in user (scope depends on role) | Dashboard numbers |
| GET | `/api/publishing/monitor` | admin, approver | Publishing health and alerts |
| GET | `/api/publishing/monitor/badge` | admin, approver | Count of problems and warnings |
| POST | `/api/publications/{pid}/resolve` | any signed-in user | Resolve Publication |
| POST | `/api/publications/{pid}/retry` | any signed-in user | Retry Publication |
| GET | `/api/publishing/targets` | any signed-in user | Targets |
| GET | `/api/recordings` | any signed-in user | List Recordings |
| GET | `/api/recordings/{rid}` | any signed-in user | Get Recording |
| POST | `/api/recordings/{rid}/proxy` | admin, editor | Request Proxy |
| GET | `/api/recordings/{rid}/proxy` | any signed-in user | Get Proxy |
| GET | `/api/recordings/{rid}/timeline` | any signed-in user | Timeline |
| GET | `/api/review` | any signed-in user | Review Queue |

## Notable behaviours
* `POST /api/exports` → 201 with the export row (`state: queued`). Same clip requested again (any user, concurrently or later) → the **existing** export with `deduplicated: true` unless `force=true`.
* Refusals: `422 missing_chunk` / `chunk_discontinuity` (gap, overlap, past last chunk), `409 proxy_not_ready`, `409` recording not complete, `507` disk below floor, `422` Out before In / clip too long.
* `GET /api/recordings/{id}/proxy` and `GET /api/exports/{id}/media` support HTTP Range (206) for seeking; `/download` sets `Content-Disposition: attachment` and writes an audit event.
* `GET /api/recordings` hides non-complete files unless `state=all` (or a specific state) is requested.
* Login: 401 invalid; 429 after repeated failures within the window.