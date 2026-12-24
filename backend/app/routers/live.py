"""Recordings that are being written right now, and their view-only live preview. Nothing here cuts or exports."""
import hashlib
import json
from fractions import Fraction

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import audit, db, security
from .. import license as L
from .. import services_jobs as jobs
from . import exports as EX
from ..media import timecode as T
from ..config import get_settings
from ..media import livepreview as LP
from .. import services_live as SL

router = APIRouter(prefix="/api/live", tags=["live"])
JOB = ("LEFT JOIN LATERAL (SELECT state FROM jobs WHERE type='livepreview' AND (payload->>'recording_id')::bigint = r.id "
       "ORDER BY id DESC LIMIT 1) j ON true ")


def _item(r):
    st = SL.read_state(r["id"]) or {}
    return {"id": r["id"], "filename": r["filename"], "size_bytes": r["size_bytes"], "first_seen": r["recorded_at"],
            "last_growth": r["last_change_seen_at"], "preview": r["job_state"] in ("queued", "running"), "preview_job": r["job_state"],
            "start_tc": st.get("start_tc"), "mode": st.get("mode"), "viewable_until_s": st.get("viewable_until_s", 0),
            "viewable_until_tc": st.get("viewable_until_tc"), "segments": len(st.get("segments", [])), "selected": r["live_selected"]}


@router.get("")
def list_live(user=Depends(security.require_user)):
    with db.conn() as c:
        rows = c.execute("SELECT r.id, r.filename, r.size_bytes, r.recorded_at, r.last_change_seen_at, r.live_selected, j.state AS job_state FROM recordings r " + JOB +
                         "WHERE r.state='UNSTABLE' ORDER BY r.id DESC LIMIT 50").fetchall()
    s = get_settings()
    return {"items": [_item(r) for r in rows], "enabled": s.live_preview_enabled, "record_all": s.live_record_all}


def _selectable():
    s = get_settings()
    if not s.live_preview_enabled:
        raise HTTPException(409, "live recording is switched off (AIRCAST_LIVE_PREVIEW_ENABLED)")
    if s.live_record_all:
        raise HTTPException(409, "every recording is captured automatically (AIRCAST_LIVE_RECORD_ALL=on)")
    return s


@router.post("/{rid}/start")
def start(rid: int, request: Request, user=Depends(security.require_editor), _lic=Depends(L.require_licensed)):
    """Selection mode: begin the live capture of one chosen recording."""
    s = _selectable()
    with db.conn() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended('live-select', 0))")   # two people cannot take the last slot together
        r = c.execute("SELECT id, state, filename FROM recordings WHERE id=%s", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        if r["state"] != "UNSTABLE":
            raise HTTPException(409, "this recording is not being written")
        job = c.execute("SELECT state, cancel_requested FROM jobs WHERE dedupe_key=%s AND state IN ('queued','running')", ("live:%d" % rid,)).fetchone()
        if job and job["cancel_requested"]:
            raise HTTPException(409, "still stopping: try again in a few seconds")
        if not job:
            n = c.execute("SELECT count(*) AS n FROM jobs WHERE type='livepreview' AND state IN ('queued','running')").fetchone()["n"]
            if n >= s.live_preview_max:
                raise HTTPException(409, "already recording %d (the limit): stop one first" % n)
        c.execute("UPDATE recordings SET live_selected=true WHERE id=%s", (rid,))
        jobs.enqueue(c, "livepreview", {"recording_id": rid}, priority=20, dedupe_key="live:%d" % rid, created_by=user["id"], max_attempts=3)
        audit.log(c, "live.started", user=user, target_type="recording", target_id=rid, ip=security.client_ip(request), detail={"recording": r["filename"]})
    return {"result": "started"}


@router.post("/{rid}/stop")
def stop(rid: int, request: Request, user=Depends(security.require_editor)):
    """Selection mode: stop the live capture. What was captured so far stays viewable."""
    _selectable()
    with db.conn() as c:
        r = c.execute("UPDATE recordings SET live_selected=false WHERE id=%s RETURNING filename", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        for j in c.execute("SELECT id FROM jobs WHERE dedupe_key=%s AND state IN ('queued','running')", ("live:%d" % rid,)).fetchall():
            jobs.cancel(c, j["id"])
        audit.log(c, "live.stopped", user=user, target_type="recording", target_id=rid, ip=security.client_ip(request), detail={"recording": r["filename"]})
    return {"result": "stopped"}


@router.get("/{rid}")
def one(rid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        r = c.execute("SELECT r.id, r.filename, r.size_bytes, r.recorded_at, r.last_change_seen_at, r.state, r.live_selected, j.state AS job_state FROM recordings r " + JOB +
                      "WHERE r.id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    st = SL.read_state(rid)
    if not st:
        raise HTTPException(404, "no live preview for this recording (yet)")
    out = _item(r)
    out.update({"segments": st["segments"], "running": r["job_state"] in ("queued", "running"), "recording_state": r["state"]})
    return out


@router.get("/{rid}/seg/{name}")
def segment(rid: int, name: str, user=Depends(security.require_user)):
    if not LP.SEG_NAME.match(name):
        raise HTTPException(404, "not found")
    f = get_settings().live_dir / str(rid) / name
    st = SL.read_state(rid)
    if not st or name not in {s["name"] for s in st["segments"]} or not f.is_file():       # only FINISHED segments are served
        raise HTTPException(404, "segment not ready")
    return FileResponse(str(f), media_type="video/mp4", headers={"Cache-Control": "no-store"})


@router.get("/{rid}/tc")
def tc(rid: int, seconds: float, user=Depends(security.require_user)):
    """Timecode of a position in the preview (start timecode + seconds). Approximate by nature: the preview is for finding a point."""
    st = SL.read_state(rid)
    if not st:
        raise HTTPException(404, "no live preview for this recording")
    return {"tc": LP.tc_at(st.get("start_tc"), SL._fr(st.get("fps")), max(0.0, seconds))}


class LiveClipIn(BaseModel):
    in_tc: str = Field(max_length=16)
    out_tc: str = Field(max_length=16)
    preset: str = Field(pattern="^(landscape|vertical|square)$")
    crop_pos: float = Field(default=0.5, ge=0, le=1)
    name: str | None = Field(default=None, max_length=200)


@router.post("/{rid}/clips", status_code=201)
def make_clip(rid: int, body: LiveClipIn, request: Request, user=Depends(security.require_editor), _lic=Depends(L.require_licensed)):
    """INSTANT clip from the live capture of a recording that is still being written (provisional; re-cut from the original when it ends)."""
    return SL.make_live_clip(user, rid, body.in_tc, body.out_tc, body.preset, body.crop_pos, body.name, security.client_ip(request))
