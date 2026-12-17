# Security architecture (Phase 1)

## Network and deployment
* Only the web tier (Caddy, 80→443 redirect and 443) is published. API, worker, indexer and PostgreSQL have **no published ports**.
* Internal TLS via Caddy (`tls internal`) or your own certificate. HSTS, CSP, frame denial, nosniff, referrer policy set by Caddy and again by the API.
* NAS is never exposed. It is mounted **read-only** on the host and again `:ro` into containers; indexer/worker refuse to start if the NAS root is writable (`AIRCAST_NAS_REQUIRE_READONLY`). Also give the AirCast NAS account **read-only share permission**.
* Containers: non-root user (uid 10001), `cap_drop: ALL`, `no-new-privileges`, API container filesystem read-only with the data volume mounted `:ro`.

## Authentication and sessions
* Argon2id password hashes; password policy (min 12, mixed case, digit); first login after admin create/reset forces a change.
* Server-side sessions: random 256-bit token in an `HttpOnly; SameSite=Strict; Secure` cookie, **only its SHA-256 stored**. Idle timeout (default 8 h) and absolute lifetime (12 h); logout, password change, disable and reset revoke sessions.
* CSRF: every non-GET request must carry `X-CSRF-Token` matching the session. `SameSite=Strict` is defence in depth.
* Login throttling per username and per IP; constant-time-ish verification for unknown users; generic error messages.

## Authorisation (RBAC)
| Role | Rights |
|---|---|
| admin | everything, user management, audit log, job control, system status |
| editor | browse, request proxies, create/cancel/retry **own** exports, download |
| approver | read-only in Phase 1 (publishing approval arrives in Phase 3) |
A person can hold several roles; their rights are the union of the roles (1.10). Scheduling, rescheduling, publishing now and the Monitor page are for admins and approvers; the Performance page shows editors only their own clips.
Clients never send file paths; they send recording ids. Server resolves paths and checks they stay inside `NAS_ROOT`.

## Data protection
* Secrets only via environment (`.env`, mode 600). Phase 3 platform tokens will be encrypted at rest with `AIRCAST_TOKEN_ENC_KEY` held outside the database.
* Audit trail is append-only at the database level (triggers) and covers login success/failure/blocks, user changes, export create/ready/download/cancel/retry/dedupe, admin actions.
* Media downloads require a session and are audited.

## Known limits / to review before production
* Penetration test and dependency audit not yet done. * No MFA/SSO (LDAP/OIDC can be added in a later phase). * Caddy root CA must be trusted on editor machines. * Rate limiting beyond login is not implemented (internal network).


## Phase 2 additions
* **Uploads** (admin branding assets, editor thumbnails) are streamed to a temp file with a hard size cap, then validated by content, not by extension or MIME type: images must open in Pillow (PNG/JPEG/WebP only; SVG and anything else rejected), are decoded and **re-encoded** (metadata and animation dropped, EXIF orientation applied), size/dimensions bounded; videos must probe as video with duration limits. Stored under server-generated names (content hash), never client paths. Caddy limits request bodies to 1 MB except the two upload routes (210 MB admin assets, 6 MB thumbnails).
* **Authorisation.** Branding administration is admin-only; thumbnails/metadata/submit are creator-or-admin; approve/reject are approver-or-admin and never on one's own submission (four-eyes). Approval is voided by any later edit.
* **Information hiding.** Server file paths in branding snapshots and exports are stripped from API responses.
* **Fonts.** Lower-third text is rendered by Pillow from fixed font files; user text is never passed to a shell or an FFmpeg filter string (it is drawn into a PNG), so there is no filter-injection surface.


## Phase 3 additions
* **Tokens**: Fernet (AES-128-CBC + HMAC) at rest; key only in the environment and refused if missing; supports key rotation (`crypto.rotate`); never returned by any API, never written to the audit log or to `state_data`; accounts removed → credentials erased. A test asserts no token text appears in ciphertext, API responses or the audit trail.
* **OAuth**: authorisation-code flow with PKCE (S256) where the provider supports it; `state` is single-use, bound to the starting administrator, expires in 15 minutes; the callback needs no session (SameSite=Strict cookies are not sent on cross-site redirects) and acts only for an *active admin* named in the state. Provider client secrets live in the environment.
* **Blast radius**: master switch + per-platform mode + per-account enable; default OFF; four-eyes already enforced by approval; only approver/admin can publish; only admin can resolve uncertain results or change switches. All of it audited (`publication.*`, `publishing.*`).
* **Outbound traffic**: only to the platform hosts above; uploads stream from local disk (the NAS is never touched by publishing).
* **Residual risks**: a compromised admin account can connect a different platform account; platform App Review/tokens belong to the newsroom's accounts, not to AirCast; no per-user platform permissions yet.
