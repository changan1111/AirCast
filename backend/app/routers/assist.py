import os
import subprocess

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import db, security
from ..config import get_settings
from ..media import assist as A

router = APIRouter(prefix="/api/assist", tags=["assist"])


def _proxy(rid):
    with db.conn() as c:
        r = c.execute("SELECT proxy_status, proxy_path FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    if r["proxy_status"] != "ready" or not r["proxy_path"] or not os.path.exists(r["proxy_path"]):
        raise HTTPException(409, "the preview is not ready")
    return r["proxy_path"]


@router.get("/{rid}/reframe")
def reframe(rid: int, start_s: float = Query(ge=0), preset: str = Query(pattern="^(vertical|square)$"),
            user=Depends(security.require_editor)):
    path = _proxy(rid)
    try:
        return {"crop_pos": A.face_crop_pos(path, start_s, 1.0 if preset == "square" else 9 / 16)}
    except (ImportError, RuntimeError) as e:
        raise HTTPException(503, "auto position is not available: %s" % e)


@router.get("/{rid}/moments")
def moments(rid: int, user=Depends(security.require_editor)):
    try:
        return {"items": A.loud_moments(get_settings().ffmpeg, _proxy(rid))}
    except (subprocess.SubprocessError, OSError):
        raise HTTPException(422, "could not read the sound of this recording")
