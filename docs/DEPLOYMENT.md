# Deployment guide (internal server, Docker Compose)

## 0. Prerequisites
* Linux server (Ubuntu 22.04/24.04 recommended), Docker Engine + Compose v2, 4+ CPU cores, 8+ GB RAM, local disk for proxies/exports (size from Phase 0 `proxy_mb_per_hour`; ~0.7 GB per 30-min chunk at 540p/CRF 26 is a typical order of magnitude; keep >= 200 GB free).
* The NAS share mounted **read-only** on the host, e.g. `/mnt/nas/recordings`:
  `//nas/recordings /mnt/nas/recordings cifs ro,credentials=/etc/aircast.cred,vers=3.0,uid=0,iocharset=utf8,noserverino 0 0` (or NFS with `ro`). The AirCast account on the NAS should have read-only permission.
* A DNS name or hosts entry for `AIRCAST_HOST` pointing at the server.
* **Phase 0 results**: set `AIRCAST_SEEK_MODE`, `AIRCAST_MAX_CONCURRENT_FFMPEG`, `AIRCAST_STABLE_SECONDS` from the report (see PHASE0_TO_PHASE1.md). The defaults are provisional.

## 1. Install
```bash
git clone <your repo> /opt/aircast && cd /opt/aircast      # or unzip the delivery
cp .env.example .env && chmod 600 .env && nano .env         # DB password, NAS path, host name, timezone, Phase 0 values
docker compose build
docker compose up -d db
docker compose run --rm migrate                              # create/upgrade schema
docker compose up -d
docker compose ps                                            # all healthy; worker and indexer running
```
Create the first administrator:
```bash
docker compose run --rm -e AIRCAST_NEW_PASSWORD='Choose-A-Long-Passw0rd' api python -m app.cli create-user admin admin "Administrator"
```
Open `https://<AIRCAST_HOST>/`, sign in, then add editors in **Admin → Users** (they must change the temporary password at first sign-in).

## 1b. Branding fonts and uploads (Phase 2)
The backend image installs `fonts-noto-core` and checks at build time that Pillow has **raqm** (needed for correct Tamil shaping). If you run without Docker, install Noto Sans + Noto Sans Tamil and set `AIRCAST_FONT_LATIN` / `AIRCAST_FONT_TAMIL`. Admin asset uploads up to 200 MB pass through Caddy (limit 210 MB); thumbnails 5 MB. Upload the logo and intro/outro in **Admin → Branding**, create a template, use *Preview* to check it on a real frame, then tell editors it exists. Editors can still export with *No branding*.

## 1c. Publishing setup (Phase 3)
1. Generate and back up `AIRCAST_TOKEN_ENC_KEY` (see `.env.example`). 2. Allow outbound HTTPS from the server to the platform hosts listed in ARCHITECTURE.md. 3. Create the provider apps and set the client ids/secrets; register the redirect URIs shown in Admin → Publishing (use a real DNS name; see PUBLISHING.md §3). 4. `docker compose up -d` (migration 003 adds the publishing tables, everything OFF). 5. Admin → Publishing: connect accounts, *Test*, rehearse in `dry run`, smoke-test, then `live`. Keep `tools/publish_smoke_test.py` output as evidence.

## 2. Trust the internal certificate
Caddy issues certificates from its own CA. Export the root once and install it on editor machines (or supply your own certificate in `frontend/Caddyfile`):
```bash
docker compose cp web:/data/caddy/pki/authorities/local/root.crt ./aircast-root.crt
```

## 3. Verify the installation
1. Admin → System status: NAS **Reachable**, disk OK, a worker alive.
2. Put a test recording on the NAS (or wait for the next chunk): it appears as *Still recording / not stable* and becomes *Complete* after the stable window; a preview file is prepared automatically.
3. Open it, mark In/Out, export 16:9 and 9:16, preview, download.
4. `docker compose exec api python -c "import os;print(os.access('/nas/recordings', os.W_OK))"` must print `False`.
5. Run the acceptance checklist in PRODUCTION_READINESS.md on **real** recordings.

## 4. Operations
| Task | Command |
|---|---|
| Logs | `docker compose logs -f worker indexer api` |
| Scan the NAS now | Admin → System status → *Scan now* |
| Update | `git pull && docker compose build && docker compose run --rm migrate && docker compose up -d` |
| Backup | `tools/backup_db.sh /backups/aircast` (cron daily); test a restore quarterly |
| Restore | `docker compose exec -T db pg_restore -U aircast -d aircast --clean < dump` |
| Change concurrency | edit `AIRCAST_MAX_CONCURRENT_FFMPEG` in `.env`, `docker compose up -d worker` |
| Free disk | exports expire after `AIRCAST_EXPORT_RETENTION_DAYS`; previews (proxies) not opened for `AIRCAST_PROXY_KEEP_DAYS` days are deleted automatically and rebuilt on demand; you can also delete them by hand from the `data` volume (set `proxy_status` none via a new scan) |
| Restart safety | `docker compose restart worker` is safe at any time: running jobs are recovered |

## 5. Capacity guidance (replace with Phase 0 evidence)
One worker container per host. Start with `MAX_CONCURRENT_FFMPEG=2`; raise only if Phase 0 showed each concurrent decode still at >= 2x real time **while the recorder is writing to the same NAS**.

## 6. Development without Docker
```bash
cd backend && pip install -r requirements-dev.txt
createdb aircast && export AIRCAST_DATABASE_URL=postgresql://... AIRCAST_NAS_ROOT=... AIRCAST_DATA_DIR=... AIRCAST_COOKIE_SECURE=false AIRCAST_NAS_REQUIRE_READONLY=false
python -m app.cli migrate && python -m app.cli create-user admin admin
uvicorn app.main:app --reload & python -m app.worker & python -m app.indexer &
cd ../frontend && npm install && npm run dev           # http://localhost:5173 (proxies /api to :8000)
```
