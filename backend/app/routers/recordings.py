import os
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import audit, db, security
from .. import services_chains as chains
from .. import services_jobs as jobs
from ..config import get_settings
from .. import services_indexer as indexer

router = APIRouter(prefix="/api/recordings", tags=["recordings"])

LIST_COLS = ("id, filename, series_key, size_bytes, recorded_at, state, state_reasons, duration_s, fps_num, fps_den, "
             "n_frames, n_frames_source, width, height, codec, interlaced, start_tc, tc_drop, proxy_status, generation, rel_path, pinned")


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
                    pinned: Optional[bool] = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                    sort: str = Query("date", pattern="^(date|name|size)$"), order: str = Query("desc", pattern="^(asc|desc)$"),
                    user=Depends(security.require_user)):
    s = get_settings()
    where, args = [], []
    if state != "all":
        where.append("state=%s")
        args.append(state)
    if pinned is not None:
        where.append("pinned=%s")
        args.append(pinned)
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


class PullIn(BaseModel):
    rel_path: str


def _tz(s):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(s.timezone)
    except Exception:
        return None


@router.get("/archive/files")
def archive_files(date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"), date_to: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                  q: Optional[str] = Query(None, max_length=200), user=Depends(security.require_editor)):
    """Files on the NAS that are not in the index, for one day, or for up to 31 days when a name search is given. Words match in any order. Read-only."""
    s = get_settings()
    tz = _tz(s)
    words = (q or "").lower().split()
    last = date_to or date
    try:
        span = (datetime.fromisoformat(last) - datetime.fromisoformat(date)).days + 1
    except ValueError:
        raise HTTPException(400, "that is not a valid date")
    if span < 1:
        raise HTTPException(400, "the To date is before the From date")
    if span > 31:
        raise HTTPException(400, "choose 31 days or fewer")
    if span > 1 and not words:
        raise HTTPException(400, "type part of the file name to search more than one day")
    try:
        files = indexer.list_files()
    except OSError:
        raise HTTPException(503, "the NAS cannot be read right now")
    root = str(s.nas_root)
    with db.conn() as c:
        have = {r["rel_path"] for r in c.execute("SELECT rel_path FROM recordings").fetchall()}
    out = []
    for path in files:
        name = os.path.basename(path).lower()
        if not all(w in name for w in words):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        if not date <= datetime.fromtimestamp(st.st_mtime, tz).date().isoformat() <= last:
            continue
        rel = os.path.relpath(path, root).replace("\\", "/")
        if rel in have:
            continue
        out.append({"rel_path": rel, "filename": os.path.basename(rel), "size_bytes": st.st_size,
                    "recorded_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()})
    out.sort(key=lambda x: x["recorded_at"])
    return {"date": date, "items": out[-200:], "total": len(out)}       # the newest 200; the screen says when there are more


def _pull_in(c, s, rel_path, user, request):
    """Bring one NAS file into the index by hand (pinned: it stays until an editor removes it). Returns {"id", "already_indexed"}."""
    root = Path(str(s.nas_root)).resolve()
    full = (root / rel_path).resolve()
    if root not in full.parents or not full.is_file() or not str(full).lower().endswith(s.extensions):
        raise HTTPException(400, "that file is not a recording on the NAS")
    rel = os.path.relpath(str(full), str(root)).replace("\\", "/")
    st = full.stat()
    r = c.execute("SELECT id FROM recordings WHERE rel_path=%s FOR UPDATE", (rel,)).fetchone()
    if r:
        c.execute("UPDATE recordings SET pinned=true WHERE id=%s", (r["id"],))
        return {"id": r["id"], "already_indexed": True}
    r = c.execute(
        "INSERT INTO recordings(rel_path, filename, series_key, size_bytes, mtime_ns, state, state_reasons, recorded_at, last_scan_at, "
        "last_change_seen_at, pinned) VALUES (%s,%s,%s,%s,%s,'UNSTABLE',%s,%s,now(), now() - make_interval(secs => %s), true) RETURNING id",
        (rel, os.path.basename(rel), indexer.series_key(rel, s.series_regex), st.st_size, st.st_mtime_ns,
         '["pulled in by an editor; being checked"]', datetime.fromtimestamp(st.st_mtime, timezone.utc), s.stable_seconds + 1)).fetchone()
    from .. import services_metrics
    services_metrics.index_started(c, r["id"], 1, rel, os.path.basename(rel), st.st_size)
    indexer._event(c, r["id"], "PULLED_IN", "an older recording was pulled into the index by %s; it stays until removed by hand" % user["username"])
    audit.log(c, "recording.pulled_in", user=user, target_type="recording", target_id=r["id"], ip=security.client_ip(request))
    return {"id": r["id"], "already_indexed": False}


@router.post("/archive/pull")
def archive_pull(body: PullIn, request: Request, user=Depends(security.require_editor)):
    """Bring one older recording back into the index. It stays until an editor removes it."""
    with db.conn() as c:
        return _pull_in(c, get_settings(), body.rel_path, user, request)


@router.get("/mode")
def index_mode(user=Depends(security.require_user)):
    """'auto' (new recordings are indexed and previewed by themselves) or 'manual' (only what an editor selects). Set by AIRCAST_INDEX_PROXY_MODE."""
    return {"mode": "manual" if get_settings().manual_mode else "auto"}


_today_cache = {"t": 0.0, "files": None, "day": None}


@router.get("/manual/today")
def manual_today(user=Depends(security.require_editor)):
    """Manual mode, right pane: EVERY file on the NAS recorded today (indexed or not) with where it stands. Read-only. The NAS listing is kept for 10 s."""
    import time as _t
    s = get_settings()
    tz = _tz(s)
    day = datetime.now(tz).date().isoformat()
    if _today_cache["files"] is None or _today_cache["day"] != day or _t.monotonic() - _today_cache["t"] > 10:
        try:
            files = indexer.list_files()
        except OSError:
            raise HTTPException(503, "the NAS cannot be read right now")
        root, out = str(s.nas_root), []
        for path in files:
            try:
                st = os.stat(path)
            except OSError:
                continue
            if datetime.fromtimestamp(st.st_mtime, tz).date().isoformat() != day:
                continue
            out.append({"rel_path": os.path.relpath(path, root).replace("\\", "/"), "filename": os.path.basename(path), "size_bytes": st.st_size,
                        "recorded_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()})
        _today_cache.update(t=_t.monotonic(), files=out, day=day)
    with db.conn() as c:
        have = {r["rel_path"]: r for r in c.execute("SELECT id, rel_path, state, proxy_status FROM recordings WHERE rel_path = ANY(%s)",
                                                    ([f["rel_path"] for f in _today_cache["files"]],)).fetchall()}
    items = []
    for f in _today_cache["files"]:
        h = have.get(f["rel_path"])
        items.append(dict(f, id=h["id"] if h else None, state=h["state"] if h else None, proxy_status=h["proxy_status"] if h else None))
    items.sort(key=lambda x: x["recorded_at"], reverse=True)
    return {"mode": "manual" if s.manual_mode else "auto", "day": day, "items": items}


class SelectIn(BaseModel):
    rel_paths: list[str]


@router.post("/manual/select")
def manual_select(body: SelectIn, request: Request, user=Depends(security.require_editor)):
    """Manual mode: index the chosen files and build their previews (newest first). A file still being checked gets its preview as soon as it is accepted."""
    s = get_settings()
    if not s.manual_mode:
        raise HTTPException(409, "manual mode is off (AIRCAST_INDEX_PROXY_MODE=auto): new recordings are indexed and previewed by themselves")
    if not body.rel_paths or len(body.rel_paths) > 200:
        raise HTTPException(400, "choose between 1 and 200 files")
    out = []
    for rel in body.rel_paths:
        try:
            with db.conn() as c:
                res = _pull_in(c, s, rel, user, request)
                rec = c.execute("SELECT id, state, proxy_status, recorded_at FROM recordings WHERE id=%s FOR UPDATE", (res["id"],)).fetchone()
                if rec["state"] == "COMPLETE" and rec["proxy_status"] in ("none", "failed"):
                    age = (datetime.now(timezone.utc) - rec["recorded_at"]).total_seconds() / 86400 if rec["recorded_at"] else 0
                    jobs.enqueue(c, "proxy", {"recording_id": rec["id"]}, priority=60 + min(int(age * 20), 39), dedupe_key="proxy:%d" % rec["id"])
                    c.execute("UPDATE recordings SET proxy_status='queued', proxy_error=NULL WHERE id=%s", (rec["id"],))
                    res["proxy"] = "queued"
                else:
                    res["proxy"] = "checking the file first" if rec["state"] != "COMPLETE" else rec["proxy_status"]
            out.append(dict(res, rel_path=rel, ok=True))
        except HTTPException as e:
            out.append({"rel_path": rel, "ok": False, "error": e.detail})
    return {"items": out, "ok": sum(1 for x in out if x["ok"])}


@router.delete("/{rid}/pin")
def archive_remove(rid: int, request: Request, user=Depends(security.require_editor)):
    """Remove an older recording that was pulled in by hand. Only its AirCast entry and preview go; the NAS file stays. Clips and exports stay."""
    s = get_settings()
    with db.conn() as c:
        r = c.execute("SELECT id, pinned, proxy_path FROM recordings WHERE id=%s FOR UPDATE", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        if not r["pinned"]:
            raise HTTPException(409, "only recordings pulled in by hand can be removed this way; others leave the index by themselves")
        if c.execute("SELECT 1 FROM jobs WHERE type='export' AND state IN ('queued','running') LIMIT 1").fetchone():
            raise HTTPException(409, "an export is running; try again when it has finished")
        c.execute("DELETE FROM jobs WHERE type='proxy' AND state='queued' AND (payload->>'recording_id')::bigint = %s", (rid,))
        chunk_files = [x["path"] for x in c.execute("SELECT path FROM recording_chunks WHERE recording_id=%s", (rid,)).fetchall()]
        c.execute("DELETE FROM recordings WHERE id=%s", (rid,))
        audit.log(c, "recording.removed", user=user, target_type="recording", target_id=rid, ip=security.client_ip(request))
    for p in [r["proxy_path"]] + chunk_files + [str(t) for t in s.thumbs_dir.glob("rec-%d-g*.jpg" % rid)]:
        try:
            if p:
                os.remove(p)
        except OSError:
            pass
    return {"removed": rid}


@router.get("/{rid}/player-link")
def player_link(rid: int, user=Depends(security.require_user)):
    """A link that opens the ORIGINAL file in the editor's desktop player (VLC). It carries only the path inside the NAS folder;
    the small helper on each PC adds that PC's own NAS location (Z:\\ on Windows, /Volumes/ingest on Mac)."""
    from urllib.parse import quote
    with db.conn() as c:
        r = c.execute("SELECT rel_path FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    return {"rel_path": r["rel_path"], "url": "aircastplayer://open?rel=" + quote(r["rel_path"], safe="")}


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
        for ch in out["chunks"]:        # parts of the recording prepared one at a time (chunk previews)
            rows = c.execute("SELECT id, start_frame, n_frames, status FROM recording_chunks WHERE recording_id=%s AND generation=%s "
                             "AND status IN ('ready','queued','processing') ORDER BY start_frame", (ch["recording_id"], ch["generation"])).fetchall()
            ch["full_ready"] = ch["proxy_status"] == "ready"
            ch["full_building"] = ch["proxy_status"] in ("queued", "processing")
            ch["windows"] = [{"id": w["id"], "start": w["start_frame"], "n": w["n_frames"]} for w in rows if w["status"] == "ready"]
            building = [w for w in rows if w["status"] != "ready"]
            ch["windows_building"] = bool(building)
            if not ch["full_ready"]:
                if ch["windows"]:            # something can be played now: the editor shows it, and exports are checked part by part on the server
                    ch["proxy_status"], ch["frames_exact"] = "ready", True
                elif building:
                    ch["proxy_status"], ch["proxy_queued"] = ("processing" if any(w["status"] == "processing" for w in building) else "queued"), all(w["status"] == "queued" for w in building)
                    j = c.execute("SELECT progress FROM jobs WHERE dedupe_key=%s AND state='running' ORDER BY id DESC LIMIT 1", ("chunk:%d" % building[0]["id"],)).fetchone()
                    ch["proxy_progress"] = float(j["progress"] or 0) if j else None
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


class ChunkReq(BaseModel):
    start_s: Optional[float] = None         # elapsed seconds from the start of the file (the 30 s extra on each side is added here)
    end_s: Optional[float] = None
    start_frame: Optional[int] = None       # or exact frames (used by "extend")
    end_frame: Optional[int] = None         # exclusive


CHUNK_MARGIN_S = 30
CHUNK_PRIORITY = 30       # a preview window an editor is waiting for runs before a full preview (50), the automatic ones (100+) and the strip/waveform/skim builds


@router.post("/{rid}/proxy-window")
def request_chunk(rid: int, body: ChunkReq, request: Request, user=Depends(security.require_editor)):
    """Prepare a preview of only part of a recording. It is ADDED to the chunks already there; ones that touch or are close are merged."""
    from ..media import chunks as CH
    with db.conn() as c:
        r = c.execute("SELECT id, state, n_frames, fps_num, fps_den, generation, proxy_status FROM recordings WHERE id=%s FOR UPDATE", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        if r["state"] != "COMPLETE" or not r["n_frames"]:
            raise HTTPException(409, "recording is not complete")
        fps, n = r["fps_num"] / r["fps_den"], int(r["n_frames"])
        if body.start_frame is not None and body.end_frame is not None:
            w0, w1 = body.start_frame, body.end_frame
        elif body.start_s is not None and body.end_s is not None:
            if body.end_s <= body.start_s:
                raise HTTPException(422, "the end time must be after the start time")
            w0, w1 = int((body.start_s - CHUNK_MARGIN_S) * fps), int(-(-(body.end_s + CHUNK_MARGIN_S) * fps // 1))
        else:
            raise HTTPException(422, "give a start and an end")
        if r["proxy_status"] == "ready":
            c.execute("UPDATE recordings SET proxy_last_used_at=now() WHERE id=%s", (rid,))
            return {"status": "ready"}
        c.execute("DELETE FROM recording_chunks WHERE recording_id=%s AND status='failed'", (rid,))
        have = [(e["id"], e["start_frame"], e["n_frames"], e["status"]) for e in
                c.execute("SELECT id, start_frame, n_frames, status FROM recording_chunks WHERE recording_id=%s AND generation=%s",
                          (rid, r["generation"])).fetchall()]
        try:
            p = CH.plan(n, fps, w0, w1, have)
        except ValueError as e:
            raise HTTPException(422, str(e))
        if p["action"] != "build":
            if p["action"] == "covered":
                c.execute("UPDATE recording_chunks SET last_used_at=now() WHERE id=%s", (p["chunk_id"],))
            return {"status": "ready" if p["action"] == "covered" else "queued", "chunk_id": p["chunk_id"]}
        cid = c.execute("INSERT INTO recording_chunks(recording_id, generation, start_frame, n_frames) VALUES (%s,%s,%s,%s) RETURNING id",
                        (rid, r["generation"], p["start"], p["end"] - p["start"])).fetchone()["id"]
        jid, _ = jobs.enqueue(c, "proxy", {"recording_id": rid, "chunk_id": cid}, priority=CHUNK_PRIORITY, dedupe_key="chunk:%d" % cid, created_by=user["id"])
        audit.log(c, "proxy.chunk_requested", user=user, target_type="recording", target_id=rid,
                  detail="frames %d-%d" % (p["start"], p["end"]), ip=security.client_ip(request))
    return {"status": "queued", "job_id": jid, "chunk_id": cid, "start_frame": p["start"], "end_frame": p["end"]}


@router.get("/{rid}/chunk/{cid}")
def get_chunk(rid: int, cid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        r = c.execute("SELECT status, path FROM recording_chunks WHERE id=%s AND recording_id=%s", (cid, rid)).fetchone()
        if not r or r["status"] != "ready" or not r["path"] or not os.path.exists(r["path"]):
            raise HTTPException(409, "that part is not ready")
        c.execute("UPDATE recording_chunks SET last_used_at=now() WHERE id=%s AND (last_used_at IS NULL OR last_used_at < now() - interval '10 minutes')", (cid,))
    return FileResponse(r["path"], media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})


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


_waiting = {"t": 0.0, "v": False}


def _previews_waiting():
    """True while a preview window is queued or being made. The picture strip, waveform and skim video wait while this is true."""
    import time as _t
    if _t.monotonic() - _waiting["t"] < 2:
        return _waiting["v"]
    with db.conn() as c:
        v = c.execute("SELECT 1 FROM jobs WHERE type='proxy' AND state IN ('queued','running') AND payload->>'chunk_id' IS NOT NULL LIMIT 1").fetchone() is not None
    _waiting["t"], _waiting["v"] = _t.monotonic(), v
    return v


def _strip_source(rid):
    """(source path on the NAS, duration, generation) of a recording, or an HTTP error."""
    with db.conn() as c:
        r = c.execute("SELECT rel_path, duration_s, generation, state FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    root = Path(str(get_settings().nas_root)).resolve()
    src = (root / r["rel_path"]).resolve()
    if root not in src.parents or not src.is_file():
        raise HTTPException(409, "the file is not reachable on the NAS right now")
    return src, float(r["duration_s"] or 0), r["generation"]


@router.get("/{rid}/strip")
def get_strip(rid: int, user=Depends(security.require_user)):
    """A picture every few seconds across the whole recording, for finding a scene fast. Starts building on the first call
    (a few seconds to about a minute); poll until status is 'ready' (tiles appear as they are made)."""
    from ..media import strip as ST
    s = get_settings()
    src, dur, gen = _strip_source(rid)
    ST.configure(s.background_ffmpeg_max, s.background_nice)
    return ST.status(s.ffmpeg, src, rid, gen, dur, s.thumbs_dir, _previews_waiting)


@router.get("/{rid}/strip/{i}")
def get_strip_tile(rid: int, i: int, g: int = Query(0), user=Depends(security.require_user)):
    from ..media import strip as ST
    s = get_settings()
    with db.conn() as c:
        r = c.execute("SELECT generation FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    p = ST.tile_path(ST.strip_dir(s.thumbs_dir, rid, r["generation"]), i)
    if i < 0 or not p.is_file():
        raise HTTPException(404, "no picture there")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/{rid}/waveform")
def get_waveform(rid: int, user=Depends(security.require_user)):
    """Loudness for every second of the recording (0-255), so speech, silence and jingles can be seen on the timeline.
    status 'none' = the file has no audio. Starts building on the first call; poll until it is not 'building'."""
    from ..media import strip as ST
    s = get_settings()
    src, dur, gen = _strip_source(rid)
    ST.configure(s.background_ffmpeg_max, s.background_nice)
    return ST.wave_status(s.ffmpeg, src, rid, gen, s.thumbs_dir, _previews_waiting)


@router.get("/{rid}/skim")
def get_skim(rid: int, user=Depends(security.require_user)):
    """A tiny (160p, video only) preview for smooth scrubbing, built in parallel in the background. For LOOKING only: its timing can be
    off by a fraction of a second, so nothing frame-exact uses it. Poll until status is 'ready' (or 'failed')."""
    from ..media import strip as ST
    s = get_settings()
    src, dur, gen = _strip_source(rid)
    ST.configure(s.background_ffmpeg_max, s.background_nice)
    return ST.skim_status(s.ffmpeg, src, rid, gen, dur, s.thumbs_dir, _previews_waiting)


@router.get("/{rid}/skim/video")
def get_skim_video(rid: int, g: int = Query(0), user=Depends(security.require_user)):
    from ..media import strip as ST
    s = get_settings()
    with db.conn() as c:
        r = c.execute("SELECT generation FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    p = ST.skim_file(ST.strip_dir(s.thumbs_dir, rid, r["generation"]))
    if not p.is_file():
        raise HTTPException(409, "the scrub video is not ready")
    return FileResponse(p, media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})
