import logging

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from . import VERSION, db
from .config import get_settings
from .routers import admin, analytics, assist, auth, branding as branding_router, exports, dashboard, jobs, license as license_router, live, markers, metrics, mpv, pending, publishing, recordings, templates

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="ClipCast API", version=VERSION, docs_url="/api/docs", openapi_url="/api/openapi.json")
for r in (auth.router, recordings.router, exports.router, exports.review_router, jobs.router, admin.router,
          branding_router.router, branding_router.admin_router, publishing.router, publishing.admin_router, pending.router, live.router, markers.router, license_router.router, assist.router, analytics.router, dashboard.router, templates.router, metrics.router, mpv.router, mpv.rec_router):
    app.include_router(r)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/"):
        if "cache-control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-store"
    elif get_settings().frontend_dir:      # no Caddy in front: the app sets the page security headers itself
        resp.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    return resp


@app.get("/api/health")
def health():
    try:
        with db.conn() as c:
            c.execute("SELECT 1")
        return {"ok": True, "version": VERSION}
    except Exception:
        return JSONResponse({"ok": False}, status_code=503)


# ---- optional: serve the built web screens (no-Docker setup). Registered LAST so every /api route wins. ----
_FRONT = get_settings().frontend_dir
if _FRONT and Path(_FRONT, "index.html").is_file():
    _ROOT = Path(_FRONT).resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "not found")
        f = (_ROOT / path).resolve()
        if path and f.is_file() and _ROOT in f.parents:          # never serve anything outside the screens folder
            h = {"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else {"Cache-Control": "no-cache"}
            return FileResponse(f, headers=h)
        return FileResponse(_ROOT / "index.html", headers={"Cache-Control": "no-cache"})
