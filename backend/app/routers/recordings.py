import os
import subprocess
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse

from .. import audit, db, security
from .. import services_chains as chains
from .. import services_jobs as jobs
from ..config import get_settings

router = APIRouter(prefix="/api/recordings", tags=["recordings"])

LIST_COLS = ("id, filename, series_key, size_bytes, recorded_at, state, state_reasons, duration_s, fps_num, fps_den, "
             "n_frames, n_frames_source, width, height, codec, interlaced, start_tc, tc_drop, proxy_status, generation, rel_path")


def _out(r):
    r = dict(r)
    if r.get("rel_path"):                                    # where the file really is: the folder (and the full path) on the NAS
        full = os.path.normpath(os.path.join(str(get_settings().nas_root), r["rel_path"]))
        r["full_path"], r["folder"] = full, os.path.dirname(full)
    if r.get("fps_num"):
        r["fps"] = "%d/%d" % (r["fps_num"], r["fps_den"])
    return r


@router.get("")
def list_recordings(q: Optional[str] = None, date_from: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                    date_to: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                    state: str = Query("COMPLETE", pattern="^(COMPLETE|UNSTABLE|INVALID|INCOMPLETE_SUSPECT|MISSING|all)$"),
                    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                    sort: str = Query("date", pattern="^(date|name|size)$"), order: str = Query("desc", pattern="^(asc|desc)$"),
                    user=Depends(security.require_user)):
    s = get_settings()
    where, args = [], []
    if state != "all":
        where.append("state=%s")
        args.append(state)
    if q:
        # loose match: every word the person typed must appear somewhere in the name, in any order
        for word in q.lower().split():
            where.append("lower(filename) LIKE %s")
            args.append("%" + word.replace("%", "").replace("_", "\\_") + "%")
    if date_from:
        where.append("(recorded_at AT TIME ZONE %s)::date >= %s::date")
        args += [s.timezone, date_from]
    if date_to:
        where.append("(recorded_at AT TIME ZONE %s)::date <= %s::date")
        args += [s.timezone, date_to]
    w = ("WHERE " + " AND ".join(where)) if where else ""
    order_col = {"date": "recorded_at", "name": "lower(filename)", "size": "size_bytes"}[sort]
    order_dir = "ASC" if order == "asc" else "DESC"
    with db.conn() as c:
        total = c.execute("SELECT count(*) AS n FROM recordings " + w, args).fetchone()["n"]
        rows = c.execute("SELECT %s FROM recordings %s ORDER BY %s %s, id DESC LIMIT %%s OFFSET %%s" % (LIST_COLS, w, order_col, order_dir),
                         args + [limit, offset]).fetchall()
    return {"total": total, "items": [_out(r) for r in rows]}


@router.get("/{rid}")
def get_recording(rid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        r = c.execute("SELECT %s, info, proxy_error FROM recordings WHERE id=%%s" % LIST_COLS, (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        ev = c.execute("SELECT at, kind, detail FROM recording_events WHERE recording_id=%s ORDER BY at DESC LIMIT 30", (rid,)).fetchall()
    out = _out(r)
    out["events"] = ev
    return out


@router.get("/{rid}/timeline")
def timeline(rid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        r = c.execute("SELECT * FROM recordings WHERE id=%s", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        if r["state"] != "COMPLETE":
            raise HTTPException(409, "recording is not complete (%s)" % r["state"])
        ctx = chains.build(c, r)
        out = chains.describe(ctx)
        for ch in out["chunks"]:        # progress of a preview that is being built, so the editor can show it
            ch["proxy_progress"], ch["proxy_queued"] = None, False
            if ch["proxy_status"] in ("queued", "processing"):
                j = c.execute("SELECT state, progress FROM jobs WHERE dedupe_key=%s AND state IN ('queued','running') ORDER BY id DESC LIMIT 1",
                              ("proxy:%d" % ch["recording_id"],)).fetchone()
                if j:
                    ch["proxy_queued"] = j["state"] == "queued"
                    ch["proxy_progress"] = float(j["progress"] or 0) if j["state"] == "running" else None
    return out


@router.post("/{rid}/proxy")
def request_proxy(rid: int, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = c.execute("SELECT id, state, proxy_status FROM recordings WHERE id=%s", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        if r["state"] != "COMPLETE":
            raise HTTPException(409, "recording is not complete")
        if r["proxy_status"] == "ready":
            c.execute("UPDATE recordings SET proxy_last_used_at=now() WHERE id=%s", (rid,))
            return {"status": "ready"}
        # editors waiting on a proxy jump the queue
        jid, created = jobs.enqueue(c, "proxy", {"recording_id": rid}, priority=50, dedupe_key="proxy:%d" % rid, created_by=user["id"])
        if not created:
            c.execute("UPDATE jobs SET priority=LEAST(priority, 50) WHERE id=%s AND state='queued'", (jid,))
        c.execute("UPDATE recordings SET proxy_status='queued', proxy_error=NULL WHERE id=%s AND proxy_status IN ('none','failed')", (rid,))
        audit.log(c, "proxy.requested", user=user, target_type="recording", target_id=rid, ip=security.client_ip(request))
    return {"status": "queued", "job_id": jid}


@router.get("/{rid}/proxy")
def get_proxy(rid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        r = c.execute("SELECT proxy_status, proxy_path, generation FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    if r["proxy_status"] != "ready" or not r["proxy_path"] or not os.path.exists(r["proxy_path"]):
        raise HTTPException(409, "proxy not ready (%s)" % r["proxy_status"])
    with db.conn() as c:     # remember it was used (at most once per 10 minutes) so the cleanup keeps what editors still open
        c.execute("UPDATE recordings SET proxy_last_used_at=now() WHERE id=%s AND (proxy_last_used_at IS NULL OR proxy_last_used_at < now() - interval '10 minutes')", (rid,))
    return FileResponse(r["proxy_path"], media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{rid}/thumbnail")
def get_thumbnail(rid: int, user=Depends(security.require_user)):
    """One cached preview frame for the thumbnail-view card. Built once from the proxy and reused after."""
    s = get_settings()
    with db.conn() as c:
        r = c.execute("SELECT proxy_status, proxy_path, generation FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    if r["proxy_status"] != "ready" or not r["proxy_path"] or not os.path.exists(r["proxy_path"]):
        raise HTTPException(409, "proxy not ready (%s)" % r["proxy_status"])
    out = s.thumbs_dir / ("rec-%d-g%d.jpg" % (rid, r["generation"]))
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp.jpg")
        try:
            subprocess.run([s.ffmpeg, "-y", "-v", "error", "-ss", "2", "-i", r["proxy_path"],
                            "-frames:v", "1", "-vf", "scale=320:-2", str(tmp)], timeout=30, check=True)
            tmp.rename(out)
        except (subprocess.SubprocessError, OSError):
            tmp.unlink(missing_ok=True)
            raise HTTPException(503, "could not make a preview frame yet")
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
