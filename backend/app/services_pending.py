"""Clips that wait for a growing recording to finish. Called by the indexer after each scan.

AirCast never cuts from a file that is still being written (cuts from growing files landed on the wrong frames in testing).
A request made while the recording is still UNSTABLE is stored as a timecode range; once the recording is COMPLETE and its proxy
is verified, the range is turned into absolute frames and sent through the normal, checked export path."""
import logging
from datetime import datetime, timezone
from fractions import Fraction

from fastapi import HTTPException

from . import audit, db, security
from . import services_jobs as jobs
from . import services_live as SL
from .config import get_settings
from .media import pending as PD
from .routers import exports as EX
from .schemas import ExportIn

log = logging.getLogger("aircast.pending")

# Codes from build_export that mean "not yet" (the next chunk may still be recording), not "never".
RETRYABLE = ("proxy_not_ready", "missing_chunk", "chunk_discontinuity")


def _finish(pid, state, message):
    with db.conn() as c:
        cur = c.execute("UPDATE pending_clips SET state=%s, message=%s, resolved_at=now() WHERE id=%s AND state='waiting'",
                        (state, (message or "")[:500], pid))
        if cur.rowcount:       # a request cancelled or resolved meanwhile is left alone, and not logged twice
            audit.log(c, "pending.%s" % state, target_type="pending_clip", target_id=pid, detail={"message": (message or "")[:300]})


def _note(pid, message):
    with db.conn() as c:
        c.execute("UPDATE pending_clips SET message=%s WHERE id=%s AND state='waiting' AND message IS DISTINCT FROM %s",
                  (message[:500], pid, message[:500]))


def resolve_waiting(instant_for=None):
    """Try every waiting clip once. Returns how many turned into exports.
    instant_for=<recording id>: only the INSTANT clips of that recording (called every few seconds by its live capture)."""
    with db.conn() as c:
        if instant_for is None:
            rows = c.execute("SELECT * FROM pending_clips WHERE state='waiting' ORDER BY id").fetchall()
        else:
            rows = c.execute("SELECT * FROM pending_clips WHERE state='waiting' AND instant AND recording_id=%s ORDER BY id", (instant_for,)).fetchall()
    made = 0
    for pc in rows:
        try:
            made += 1 if _try(pc) else 0
        except Exception:
            log.exception("pending clip %s failed to resolve", pc["id"])
    return made


def _try(pc):
    s = get_settings()
    pid = pc["id"]
    with db.conn() as c:
        rec = c.execute("SELECT * FROM recordings WHERE id=%s", (pc["recording_id"],)).fetchone()
        user = c.execute("SELECT id, username, display_name, role, roles, is_active FROM users WHERE id=%s", (pc["created_by"],)).fetchone()
    age_min = (datetime.now(timezone.utc) - pc["created_at"]).total_seconds() / 60
    if not user or not user["is_active"]:
        _finish(pid, "failed", "The person who asked for this clip is no longer active")
        return False
    if not security.has_role(user, "admin", "editor"):
        _finish(pid, "failed", "The person who asked for this clip can no longer make clips")
        return False
    if age_min > s.pending_max_wait_minutes:
        _finish(pid, "failed", "Gave up after %d minutes: the recording did not become ready (%s)"
                % (s.pending_max_wait_minutes, rec["state"] if rec else "gone"))
        return False
    if not rec or rec["state"] == "MISSING":
        _note(pid, "Waiting: the recording is not visible on the NAS")
        return False
    if rec["state"] in ("INVALID", "INCOMPLETE_SUSPECT"):
        _finish(pid, "failed", "The finished recording failed its checks (%s)" % rec["state"])
        return False
    if pc["instant"] and rec["state"] == "UNSTABLE":
        return _try_instant(pc, rec, user)
    if rec["state"] != "COMPLETE":
        _note(pid, "Waiting for the recording to finish" + ((": " + "; ".join(rec["state_reasons"])) if rec["state"] == "UNSTABLE" and rec["state_reasons"] else ""))
        return False
    if rec["proxy_status"] != "ready":
        if rec["proxy_status"] == "none":
            with db.conn() as c:
                jobs.enqueue(c, "proxy", {"recording_id": rec["id"]}, priority=50, dedupe_key="proxy:%d" % rec["id"])
                c.execute("UPDATE recordings SET proxy_status='queued' WHERE id=%s AND proxy_status='none'", (rec["id"],))
        _note(pid, "Recording finished. Waiting for its preview to be built and verified")
        return False
    fps = Fraction(rec["fps_num"], rec["fps_den"])
    try:
        i, o = PD.resolve_range(rec["start_tc"], fps, bool(rec["tc_drop"]), rec["n_frames"], pc["in_tc"], pc["out_tc"], pc["until_end"])
    except PD.PendingError as e:
        _finish(pid, "failed", str(e))
        return False
    body = ExportIn(anchor_recording_id=rec["id"], in_frame=i, out_frame=o, preset=pc["preset"], crop_pos=pc["crop_pos"], name=pc["name"])
    try:
        with db.conn() as c:
            ex = EX.build_export(c, user, body, None)
            cur = c.execute("UPDATE pending_clips SET state='created', export_id=%s, message=%s, resolved_at=now() WHERE id=%s AND state='waiting'",
                            (ex["id"], "Export #%d queued from the finished recording" % ex["id"], pid))
            if not cur.rowcount:
                return False       # cancelled or resolved by another pass while the export was being planned
            audit.log(c, "pending.created", user=user, target_type="pending_clip", target_id=pid, detail={"export": ex["id"]})
        return True
    except HTTPException as e:
        d = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
        if d.get("code") in RETRYABLE or e.status_code == 507:
            _note(pid, "Waiting: %s" % d.get("message", "not ready yet"))
            return False
        _finish(pid, "failed", d.get("message", "the clip could not be made"))
        return False


def _try_instant(pc, rec, user):
    """Cut from the live capture the moment it has passed Out. Until then keep waiting; if the capture cannot do it, the clip is made from
    the finished file instead (the normal path, once the recording is complete)."""
    pid = pc["id"]
    try:
        ex = SL.make_live_clip(user, rec["id"], pc["in_tc"], pc["out_tc"], pc["preset"], pc["crop_pos"], pc["name"], None)
    except HTTPException as e:
        d = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
        if d.get("code") == "not_captured_yet" or "has not started" in d.get("message", ""):
            _note(pid, d.get("message", "Waiting for the live capture"))
            return False
        if e.status_code == 409:                      # e.g. the recording just finished: the normal path takes it from here
            _note(pid, "Waiting for the recording to finish")
            return False
        _finish(pid, "failed", d.get("message", "the instant clip could not be made"))
        return False
    with db.conn() as c:
        cur = c.execute("UPDATE pending_clips SET state='created', export_id=%s, message=%s, resolved_at=now() WHERE id=%s AND state='waiting'",
                        (ex["id"], "Instant clip #%d queued from the live capture (provisional; the final-quality version follows when the recording ends)" % ex["id"], pid))
        if cur.rowcount:
            audit.log(c, "pending.created", user=user, target_type="pending_clip", target_id=pid, detail={"export": ex["id"], "instant": True})
    return bool(cur.rowcount)
