#!/usr/bin/env python3
"""Regenerate docs/API.md and docs/openapi.json from the FastAPI app (keeps documentation in sync with code)."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("AIRCAST_DATABASE_URL", "postgresql://x:x@localhost/x")
from app.main import app  # noqa: E402

ROLE = {"/api/admin": "admin", "/api/auth/login": "public", "/api/health": "public"}
EDITOR_ONLY = {("POST", "/api/exports"), ("POST", "/api/exports/{eid}/cancel"), ("POST", "/api/exports/{eid}/retry"),
               ("POST", "/api/recordings/{rid}/proxy"), ("POST", "/api/jobs/{jid}/cancel"), ("POST", "/api/jobs/{jid}/retry"),
               ("POST", "/api/pending-clips"), ("POST", "/api/pending-clips/{pid}/cancel"),
               ("POST", "/api/live/{rid}/clips")}


def role(method, path):
    if path in ("/api/auth/login", "/api/health"):
        return "public"
    if path.startswith("/api/admin"):
        return "admin"
    if (method, path) in EDITOR_ONLY:
        return "admin, editor"
    return "any signed-in user"


def main():
    spec = app.openapi()
    (ROOT / "docs" / "openapi.json").write_text(json.dumps(spec, indent=1))
    L = ["# API specification (generated from the code: `python tools/gen_api_doc.py`)", "",
         "Base path `/api`. JSON in/out. Auth: session cookie `aircast_session` (HttpOnly). Every **non-GET** request must send header "
         "`X-CSRF-Token` (value returned by `/api/auth/login` and `/api/auth/me`). Interactive docs at `/api/docs`; full schema in `openapi.json`.", "",
         "Conventions: frames are **absolute timecode-space integers** (`in_frame` inclusive, `out_frame` exclusive); fps is rational (`fps_num/fps_den`). "
         "Errors: `{\"detail\": \"message\"}` or `{\"detail\": {\"code\": \"missing_chunk\", \"message\": \"...\"}}`.", "",
         "| Method | Path | Access | Summary |", "|---|---|---|---|"]
    for path, methods in sorted(spec["paths"].items()):
        for m, op in methods.items():
            doc = (op.get("summary") or "").replace("|", "/")
            L.append("| %s | `%s` | %s | %s |" % (m.upper(), path, role(m.upper(), path), doc))
    L += ["", "## Notable behaviours",
          "* `POST /api/exports` → 201 with the export row (`state: queued`). Same clip requested again (any user, concurrently or later) → the **existing** export with `deduplicated: true` unless `force=true`.",
          "* Refusals: `422 missing_chunk` / `chunk_discontinuity` (gap, overlap, past last chunk), `409 proxy_not_ready`, `409` recording not complete, `507` disk below floor, `422` Out before In / clip too long.",
          "* `GET /api/recordings/{id}/proxy` and `GET /api/exports/{id}/media` support HTTP Range (206) for seeking; `/download` sets `Content-Disposition: attachment` and writes an audit event.",
          "* `GET /api/recordings` hides non-complete files unless `state=all` (or a specific state) is requested.",
          "* Login: 401 invalid; 429 after repeated failures within the window."]
    (ROOT / "docs" / "API.md").write_text("\n".join(L))
    print("written docs/API.md and docs/openapi.json,", sum(len(v) for v in spec["paths"].values()), "operations")


if __name__ == "__main__":
    main()
