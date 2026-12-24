"""Live preview bookkeeping: start previews for recordings that are growing, and read what exists on disk for the API."""
import hashlib
import json
import logging
from fractions import Fraction

from fastapi import HTTPException

from . import audit, db
from . import services_jobs as jobs
from .config import get_settings
from .media import livepreview as LP
from .media import timecode as T

log = logging.getLogger("aircast.live")


def ensure_previews():
    """Called by the indexer after each scan. Starts a preview for each recording that is UNSTABLE and has been seen GROWING
    (a file merely waiting to be validated is not previewed). At most `live_preview_max` at a time."""
    s = get_settings()
    if not s.live_preview_enabled:
        return 0
    started = 0
    with db.conn() as c:
        active = c.execute("SELECT count(*) AS n FROM jobs WHERE type='livepreview' AND state IN ('queued','running')").fetchone()["n"]
        rows = c.execute("SELECT id FROM recordings WHERE state='UNSTABLE' AND generation >= 2 AND last_change_seen_at > now() - interval '3 minutes' "
                         "AND (%s OR live_selected) ORDER BY id", (s.live_record_all,)).fetchall()
        for r in rows:
            if active + started >= s.live_preview_max:
                break
            jid, created = jobs.enqueue(c, "livepreview", {"recording_id": r["id"]}, priority=20, dedupe_key="live:%d" % r["id"], max_attempts=3)
            if created:
                started += 1
    try:
        finalize_live_clips()
    except Exception:
        log.exception("final-quality re-cut of live clips failed")
    return started


def finalize_live_clips():
    """When the recording behind an instant (provisional) clip is finished and checked, cut the SAME frames from the original at full
    quality, then link it (provisional.superseded_by). Frame numbers are file positions, so the two clips cover the same pictures."""
    from .media import timecode as T
    from .routers import exports as EX
    from .schemas import ExportIn
    with db.conn() as c:
        rows = c.execute("SELECT e.id, e.name, e.preset, e.crop_pos, e.created_by, e.segments, e.anchor_recording_id AS rid, r.start_tc, r.fps_num, r.fps_den, r.tc_drop "
                         "FROM exports e JOIN recordings r ON r.id=e.anchor_recording_id WHERE e.source_kind='live' AND e.provisional AND e.superseded_by IS NULL "
                         "AND e.state='ready' AND r.state='COMPLETE' AND r.proxy_status='ready' ORDER BY e.id LIMIT 20").fetchall()
    for e in rows:
        fps = Fraction(e["fps_num"], e["fps_den"])
        start = T.tc_to_frames(e["start_tc"], fps, bool(e["tc_drop"]))
        sg = e["segments"][0]
        body = ExportIn(anchor_recording_id=e["rid"], in_frame=start + sg["first_frame"], out_frame=start + sg["first_frame"] + sg["n_frames"],
                        preset=e["preset"], crop_pos=e["crop_pos"], name=((e["name"] or "Clip") + " (final)")[:200])
        try:
            with db.conn() as c:
                user = c.execute("SELECT id, username, display_name, role, roles, is_active FROM users WHERE id=%s", (e["created_by"],)).fetchone()
                if not user or not user["is_active"]:
                    continue
                final = EX.build_export(c, user, body, None)
                c.execute("UPDATE exports SET superseded_by=%s WHERE id=%s", (final["id"], e["id"]))
                audit.log(c, "export.final_queued", user=user, target_type="export", target_id=e["id"], detail={"final": final["id"]})
        except HTTPException as ex:
            log.info("final re-cut of export %s waits: %s", e["id"], ex.detail)


def read_state(rid):
    """What exists for one recording: finished segments, start timecode, fps. None if no preview was ever started."""
    s = get_settings()
    d = s.live_dir / str(rid)
    if not d.is_dir():
        return None
    meta = {}
    try:
        meta = json.loads((d / "meta.json").read_text())
    except (OSError, ValueError):
        pass
    try:
        segs = LP.parse_list((d / "segments.csv").read_text())
    except OSError:
        segs = []
    fps = meta.get("fps")
    until = LP.viewable_until(segs)
    return {"start_tc": meta.get("start_tc"), "fps": fps, "mode": meta.get("mode"), "segments": segs, "viewable_until_s": until,
            "viewable_until_tc": LP.tc_at(meta.get("start_tc"), _fr(fps), until) if fps else None}


def _fr(f):
    try:
        n, d = str(f).split("/")
        return Fraction(int(n), int(d))
    except (ValueError, ZeroDivisionError):
        return Fraction(25)


def make_live_clip(user, rid, in_tc, out_tc, preset, crop_pos=0.5, name=None, ip=None):
    """INSTANT clip from the live capture of a recording that is still being written. Provisional: when the recording is finished AirCast
    re-cuts the same frames from the original at full quality and links it. Raises HTTPException (409 code not_captured_yet when the
    capture has not reached Out yet)."""
    from .routers import exports as EX
    s = get_settings()
    with db.conn() as c:
        r = c.execute("SELECT id, state, filename FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "recording not found")
    if r["state"] != "UNSTABLE":
        raise HTTPException(409, "this recording is finished: open it in the editor instead")
    st = read_state(rid)
    table = LP.read_frames(s.live_dir / str(rid))
    if not st or not st.get("start_tc") or not st.get("fps") or not table["segments"]:
        raise HTTPException(409, "the live capture has not started yet (it needs about 15 to 20 seconds, and the recording's start timecode)")
    fps, start_tc = _fr(st["fps"]), st["start_tc"]
    drop = ";" in start_tc
    try:
        start_f, day = T.tc_to_frames(start_tc, fps, drop), T.frames_per_day(fps, drop)
        i = T.tc_to_frames(in_tc.strip(), fps, drop)
        o = T.tc_to_frames(out_tc.strip(), fps, drop) + 1
    except ValueError:
        raise HTTPException(422, "a timecode is not valid (use HH:MM:SS:FF for this recording)")
    if i < start_f:
        i += day
    while o <= i:
        o += day
    i0, i1, cap = i - start_f, o - start_f, LP.captured_frames(table)
    if not (0 <= i0 < i1):
        raise HTTPException(422, "the In point is before the start of this recording, or Out is not after In")
    if i1 > cap:
        raise HTTPException(409, {"code": "not_captured_yet", "message": "The capture has only reached %s. Wait until it passes your Out point, then try again."
                                  % (LP.tc_at(start_tc, fps, cap / float(fps)) or "%d frames" % cap)})
    n = i1 - i0
    if n > s.max_clip_minutes * 60 * float(fps):
        raise HTTPException(422, "clip longer than the %d-minute limit" % s.max_clip_minutes)
    dedupe = hashlib.sha256(json.dumps(["live", rid, i0, n, preset, round(crop_pos, 4)]).encode()).hexdigest()
    with db.conn() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (dedupe,))
        ex = c.execute(EX.SELECT + "WHERE e.dedupe_key=%s AND e.state IN ('queued','running','ready') ORDER BY e.id DESC LIMIT 1", (dedupe,)).fetchone()
        if ex:
            out = EX._row(ex)
            out["deduplicated"] = True
            return out
        seg = [{"live": True, "recording_id": rid, "generation": 0, "first_frame": i0, "local_in": i0, "n_frames": n}]
        e = c.execute("INSERT INTO exports(created_by, name, anchor_recording_id, preset, crop_pos, in_frame, out_frame, n_frames, fps_num, fps_den, tc_drop, "
                      "in_tc, out_tc, duration_s, segments, dedupe_key, source_kind, provisional) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'live',true) RETURNING id",
                      (user["id"], name, rid, preset, crop_pos, start_f + i0, start_f + i1, n, fps.numerator, fps.denominator, drop,
                       in_tc.strip(), out_tc.strip(), float(n / fps), json.dumps(seg), dedupe)).fetchone()
        jid, _ = jobs.enqueue(c, "export", {"export_id": e["id"]}, priority=5, dedupe_key="export:%d" % e["id"], created_by=user["id"])
        c.execute("UPDATE exports SET job_id=%s WHERE id=%s", (jid, e["id"]))
        audit.log(c, "export.created", user=user, target_type="export", target_id=e["id"], ip=ip,
                  detail={"live": True, "recording": r["filename"], "in": in_tc, "out": out_tc, "frames": n})
        row = EX._get(c, e["id"])
    return EX._row(row)
