import hashlib
import json
import os
import shutil
import tempfile
from fractions import Fraction
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import license as L
from .. import audit, branding, db, security, thumbs
from .. import services_chains as chains
from .. import services_jobs as jobs
from ..config import get_settings
from ..media import timecode as T
from ..media import pieces as PC
from ..media import stacked as STK
from ..media import timeline as TL
from ..schemas import ExportIn
from ..services_storage import disk_ok, free_gb

router = APIRouter(prefix="/api/exports", tags=["exports"])
review_router = APIRouter(prefix="/api/review", tags=["review"])

# One plain status for people, built from the export's own state, the review step and what has been posted:
#   draft (being prepared) -> in_review (yet to approve) -> approved (yet to publish) -> published;  rejected;  failed / cancelled / expired.
_LIVE_POST = "pp.export_id=e.id AND pp.state='published' AND pp.mode='live'"
LIFECYCLE = ("(CASE WHEN e.state IN ('failed','cancelled','expired') THEN e.state WHEN e.state IN ('queued','running') THEN 'draft' "
             "WHEN e.review_state='submitted' THEN 'in_review' WHEN e.review_state='rejected' THEN 'rejected' "
             "WHEN e.review_state='approved' THEN (CASE WHEN EXISTS (SELECT 1 FROM publications pp WHERE " + _LIVE_POST + ") THEN 'published' ELSE 'approved' END) "
             "ELSE 'draft' END)")
STATUSES = ("draft", "in_review", "approved", "published", "rejected", "failed", "cancelled", "expired")
# An editor must look at this: the export failed, or the approver sent the clip back. Cleared by Dismiss, by a retry, or by fixing and resubmitting.
ALERT = ("COALESCE((e.state='failed' AND (e.alert_ack_at IS NULL OR e.alert_ack_at < COALESCE(e.finished_at, e.created_at))) OR "
         "(e.state='ready' AND e.review_state='rejected' AND (e.alert_ack_at IS NULL OR e.alert_ack_at < COALESCE(e.reviewed_at, e.created_at))), false)")

SELECT = ("SELECT e.*, u.display_name AS created_by_name, j.progress, j.attempts, "
          "su.display_name AS submitted_by_name, ru.display_name AS reviewed_by_name, bt.name AS branding_template_name, "
          + LIFECYCLE + " AS lifecycle, " + ALERT + " AS needs_alert, "
          "(SELECT count(*) FROM publications pp WHERE " + _LIVE_POST + ") AS published_count, "
          "COALESCE((SELECT array_agg(DISTINCT pp.platform ORDER BY pp.platform) FROM publications pp WHERE " + _LIVE_POST + "), ARRAY[]::text[]) AS published_platforms, "
          "(SELECT count(*) FROM publications pp WHERE pp.export_id=e.id AND pp.state='queued' AND pp.scheduled_at > now()) AS scheduled_count, "
          "(SELECT min(pp.scheduled_at) FROM publications pp WHERE pp.export_id=e.id AND pp.state='queued' AND pp.scheduled_at > now()) AS next_scheduled_at "
          "FROM exports e JOIN users u ON u.id=e.created_by LEFT JOIN jobs j ON j.id=e.job_id "
          "LEFT JOIN users su ON su.id=e.submitted_by LEFT JOIN users ru ON ru.id=e.reviewed_by "
          "LEFT JOIN branding_templates bt ON bt.id=e.branding_template_id ")


def _row(r):
    r = dict(r)
    r.pop("output_path", None)
    r.pop("thumbnail_path", None)
    r.pop("dedupe_key", None)
    r["segments"] = [{"recording_id": x["recording_id"], "n_frames": x["n_frames"]} for x in r["segments"]]
    b = r.get("branding")
    if b:
        r["branding"] = {k: ({kk: vv for kk, vv in v.items() if kk != "path"} if isinstance(v, dict) else v) for k, v in b.items()}
    if r.get("stack"):
        r["stack"] = {k: v for k, v in r["stack"].items() if k != "segments_b"}
    r["has_thumbnail"] = bool(r.get("thumbnail_source"))
    return r


def _get(c, eid, lock=False):
    r = c.execute(SELECT + "WHERE e.id=%s" + (" FOR UPDATE OF e" if lock else ""), (eid,)).fetchone()
    if not r:
        raise HTTPException(404, "export not found")
    return r


def _owner_or_admin(r, user):
    if not security.has_role(user, "admin") and r["created_by"] != user["id"]:
        raise HTTPException(403, "only the creator or an administrator can do this")


def _reset_review(c, r, user, reason, request):
    """Any change after submission voids the review: the approver must see what will be published."""
    if r["review_state"] in ("submitted", "approved", "rejected"):
        c.execute("UPDATE exports SET review_state='draft', review_checklist=NULL, submitted_by=NULL, submitted_at=NULL, "
                  "reviewed_by=NULL, reviewed_at=NULL, review_note=NULL WHERE id=%s", (r["id"],))
        audit.log(c, "export.review_reset", user=user, target_type="export", target_id=r["id"], ip=security.client_ip(request),
                  detail={"was": r["review_state"], "reason": reason})
        # posts scheduled for later were approved as they were: cancel them now, not at posting time
        for p in c.execute("SELECT id, job_id FROM publications WHERE export_id=%s AND state='queued' AND scheduled_at > now() FOR UPDATE", (r["id"],)).fetchall():
            if jobs.cancel(c, p["job_id"]) == "cancelled":
                c.execute("UPDATE publications SET state='cancelled', finished_at=now(), error_class='review_reset', last_error=%s WHERE id=%s",
                          ("scheduled post cancelled: the clip was changed after approval (%s) and must be approved again" % reason, p["id"]))
                audit.log(c, "publication.schedule_voided", user=user, target_type="publication", target_id=p["id"], ip=security.client_ip(request),
                          detail={"export": r["id"], "reason": reason})


# ------------------------------------------------------------------------------------------ create / list / read
def _plan_stack(c, st, fps, n_a, anchors, not_ready):
    """Validate and plan the bottom clip of a stacked export (or the single clip of the side layout). Returns (stack_row_for_db, total_output_frames)."""
    s = get_settings()
    side = st.layout == "side"
    a_has = all(bool(a["audio"]) for a in anchors)
    try:
        if side:
            STK.side_geometry(st.left_pct, st.split_pct, st.clip_b is not None)
        else:
            STK.band_heights(st.top_pct, st.text_pct)
    except STK.StackError as e:
        raise HTTPException(422, {"code": "stack_layout", "message": str(e)})
    if st.clip_b is None:                                        # side layout with one clip: the text pane and the clip only
        if st.audio != "a":
            raise HTTPException(422, {"code": "stack_audio", "message": "with one clip the sound can only come from it"})
        if not a_has:
            raise HTTPException(422, {"code": "stack_audio", "message": "the clip has no audio track"})
        if n_a > int(s.max_clip_minutes * 60 * float(fps)):
            raise HTTPException(422, "clip longer than the %d-minute limit" % s.max_clip_minutes)
        row = st.model_dump(exclude={"clip_b"})
        row["clip_b"], row["segments_b"] = None, []
        row["main_frames"], row["b_frames_at_out_rate"], row["a_frames"] = n_a, 0, n_a
        row["clip_a_has_audio"], row["clip_b_has_audio"] = a_has, False
        return row, n_a
    pb = st.clip_b
    n_b = pb.out_frame - pb.in_frame
    if n_b <= 0:
        raise HTTPException(422, "bottom clip: Out must be after In")
    rb = c.execute("SELECT * FROM recordings WHERE id=%s", (pb.recording_id,)).fetchone()
    if not rb:
        raise HTTPException(404, "bottom clip: recording not found")
    if rb["state"] != "COMPLETE":
        raise HTTPException(409, "bottom clip: recording is not complete (%s)" % rb["state"])
    ctx = chains.build(c, rb)
    try:
        psegs = chains.plan(ctx, pb.in_frame, pb.out_frame)
    except TL.MissingChunkError as e:
        raise HTTPException(422, {"code": "missing_chunk", "message": "bottom clip: " + str(e)})
    except TL.ChunkGapError as e:
        raise HTTPException(422, {"code": "chunk_discontinuity", "message": "bottom clip: " + str(e)})
    for sg in psegs:
        r = ctx["rows"][sg["recording_id"]]
        if not _preview_ok(c, r, sg) and r["filename"] not in not_ready:
            not_ready.append(r["filename"])
    fps_b = Fraction(rb["fps_num"], rb["fps_den"])
    try:
        segs_b, nb = PC.combine([psegs], [fps_b], s.max_pieces, int(s.max_clip_minutes * 60 * float(fps_b)))
    except PC.PieceError as e:
        raise HTTPException(422, "bottom clip: " + str(e))
    total, nb_out = STK.total_frames(n_a, fps, nb, fps_b)
    if total > int(s.max_clip_minutes * 60 * float(fps)):
        raise HTTPException(422, "clip longer than the %d-minute limit" % s.max_clip_minutes)
    b_has = bool(rb["audio"])
    if (st.audio == "a" and not a_has) or (st.audio == "b" and not b_has) or (st.audio == "mix" and not (a_has or b_has)):
        raise HTTPException(422, {"code": "stack_audio", "message": "the clip chosen for the sound has no audio track. Pick the other clip or the mix"})
    fps_t = lambda x: T.frames_to_tc(x, fps_b, bool(rb["tc_drop"])) if rb["start_tc"] else None
    row = st.model_dump(exclude={"clip_b"})
    row["clip_b"] = {"recording_id": rb["id"], "filename": rb["filename"], "in_frame": pb.in_frame, "out_frame": pb.out_frame, "n_frames": nb,
                     "in_tc": fps_t(pb.in_frame), "out_tc": fps_t(pb.out_frame - 1), "fps": "%d/%d" % (rb["fps_num"], rb["fps_den"])}
    row["segments_b"] = segs_b
    row["main_frames"], row["b_frames_at_out_rate"], row["a_frames"] = total, nb_out, n_a
    row["clip_a_has_audio"], row["clip_b_has_audio"] = a_has, b_has
    return row, total



def _preview_ok(c, r, sg):
    """The preview used to check the export is ready: the whole recording decoded, or chunk previews that cover the piece's first and last frame."""
    if r["proxy_status"] == "ready" and r["n_frames_source"] == "decoded":
        return True
    first, last = sg["local_in"], sg["local_in"] + sg["n_frames"] - 1

    def covered(f):
        return c.execute("SELECT 1 FROM recording_chunks WHERE recording_id=%s AND generation=%s AND status='ready' "
                         "AND start_frame<=%s AND start_frame+n_frames>%s LIMIT 1", (r["id"], r["generation"], f, f)).fetchone() is not None
    return covered(first) and covered(last)


@router.post("", status_code=201)
def create_export(body: ExportIn, request: Request, user=Depends(security.require_editor), _lic=Depends(L.require_licensed)):
    with db.conn() as c:
        return build_export(c, user, body, security.client_ip(request))


def build_export(c, user, body: ExportIn, ip=None):
    """Validate a clip request against the recordings, plan its segments and queue the export, inside the caller's transaction.
    One range or several pieces joined in order. Used by the API route and by clips that waited for a recording to finish.
    Raises HTTPException when the request cannot be made."""
    s = get_settings()
    pieces = body.piece_list()
    plans, fps_list, anchors, not_ready, piece_info = [], [], [], [], []
    for i, pc in enumerate(pieces, start=1):
        tag = ("piece %d: " % i) if len(pieces) > 1 else ""
        n = pc.out_frame - pc.in_frame
        if n <= 0:
            raise HTTPException(422, tag + "Out must be after In")
        anchor = c.execute("SELECT * FROM recordings WHERE id=%s", (pc.recording_id,)).fetchone()
        if not anchor:
            raise HTTPException(404, tag + "recording not found")
        if anchor["state"] != "COMPLETE":
            raise HTTPException(409, tag + "recording is not complete (%s)" % anchor["state"])
        ctx = chains.build(c, anchor)
        try:
            psegs = chains.plan(ctx, pc.in_frame, pc.out_frame)
        except TL.MissingChunkError as e:
            raise HTTPException(422, {"code": "missing_chunk", "message": tag + str(e)})
        except TL.ChunkGapError as e:
            raise HTTPException(422, {"code": "chunk_discontinuity", "message": tag + str(e)})
        for sg in psegs:
            r = ctx["rows"][sg["recording_id"]]
            if not _preview_ok(c, r, sg) and r["filename"] not in not_ready:
                not_ready.append(r["filename"])
        fps_i = Fraction(anchor["fps_num"], anchor["fps_den"])
        drop_i, has_tc_i = bool(anchor["tc_drop"]), bool(anchor["start_tc"])
        plans.append(psegs)
        fps_list.append(fps_i)
        anchors.append(anchor)
        piece_info.append({"recording_id": anchor["id"], "in_frame": pc.in_frame, "out_frame": pc.out_frame, "n_frames": n,
                           "in_tc": T.frames_to_tc(pc.in_frame, fps_i, drop_i) if has_tc_i else None,
                           "out_tc": T.frames_to_tc(pc.out_frame - 1, fps_i, drop_i) if has_tc_i else None})
    fps, anchor = fps_list[0], anchors[0]
    try:
        segs, n = PC.combine(plans, fps_list, s.max_pieces, int(s.max_clip_minutes * 60 * float(fps)))
    except PC.PieceError as e:
        raise HTTPException(422, ("clip longer than the %d-minute limit" % s.max_clip_minutes) if "longer" in str(e) else str(e))
    stack_row, n_out = None, n
    if body.stack:
        stack_row, n_out = _plan_stack(c, body.stack, fps, n, anchors, not_ready)
    if not_ready:
        raise HTTPException(409, {"code": "proxy_not_ready",
                                  "message": "frame counts are verified when the proxy is built; wait for: " + ", ".join(not_ready)})
    if not disk_ok(1.0):
        raise HTTPException(507, "insufficient free disk space (%.0f GB free)" % free_gb())
    snap, template = None, None
    if body.branding_template_id:
        template = c.execute("SELECT * FROM branding_templates WHERE id=%s AND active", (body.branding_template_id,)).fetchone()
        if not template:
            raise HTTPException(422, "branding template not found or inactive")
    try:
        snap = branding.resolve(c, template, body.preset, body.lower_third_text)
    except branding.BrandingError as e:
        raise HTTPException(422, {"code": "branding", "message": str(e)})
    drop = bool(anchor["tc_drop"])
    in_tc, out_tc = piece_info[0]["in_tc"], piece_info[-1]["out_tc"]
    dedupe = hashlib.sha256(json.dumps([[x["recording_id"], x["generation"], x["local_in"], x["n_frames"]] for x in segs]
                                       + [body.preset, round(body.crop_pos, 4), branding.snapshot_fingerprint(snap)]
                                       + ([stack_row] if stack_row else [])).encode()).hexdigest()
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (dedupe,))
    if not body.force:
        ex = c.execute(SELECT + "WHERE e.dedupe_key=%s AND e.state IN ('queued','running','ready') ORDER BY e.id DESC LIMIT 1", (dedupe,)).fetchone()
        if ex:
            audit.log(c, "export.deduplicated", user=user, target_type="export", target_id=ex["id"], ip=ip)
            out = _row(ex)
            out["deduplicated"] = True
            return out
    e = c.execute(
        "INSERT INTO exports(created_by, name, anchor_recording_id, preset, crop_pos, in_frame, out_frame, n_frames, fps_num, fps_den, "
        "tc_drop, in_tc, out_tc, duration_s, segments, dedupe_key, title, description, branding_template_id, branding, lower_third_text, pieces, stack) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (user["id"], body.name, anchor["id"], body.preset, body.crop_pos, pieces[0].in_frame, pieces[-1].out_frame, n_out,
         anchor["fps_num"], anchor["fps_den"], drop, in_tc, out_tc, float(n_out / fps), json.dumps(segs), dedupe,
         body.title, body.description, template["id"] if template and snap else None,
         json.dumps(snap) if snap else None, (body.lower_third_text or None),
         json.dumps(piece_info) if len(pieces) > 1 else None, json.dumps(stack_row) if stack_row else None)).fetchone()
    jid, _ = jobs.enqueue(c, "export", {"export_id": e["id"]}, priority=10, dedupe_key="export:%d" % e["id"], created_by=user["id"])
    c.execute("UPDATE exports SET job_id=%s WHERE id=%s", (jid, e["id"]))
    audit.log(c, "export.created", user=user, target_type="export", target_id=e["id"], ip=ip,
              detail={"preset": body.preset, "crop_pos": body.crop_pos, "in_tc": in_tc, "out_tc": out_tc, "frames": n, "pieces": len(pieces),
                      "segments": [x["recording_id"] for x in segs],
                      "branding": (snap or {}).get("template_name"), "lower_third": bool(snap and snap.get("lower_third")),
                      "stacked": ({"layout": stack_row["layout"], "clip_b": (stack_row["clip_b"] or {}).get("recording_id"), "audio": stack_row["audio"]} if stack_row else None)})
    row = _get(c, e["id"])
    return _row(row)


@router.get("")
def list_exports(mine: bool = True, state: Optional[str] = None, status: Optional[str] = Query(None, pattern="^(draft|in_review|approved|published|rejected|failed|cancelled|expired)$"),
                 limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), user=Depends(security.require_user)):
    where, args = [], []
    if mine:
        where.append("e.created_by=%s")
        args.append(user["id"])
    if state:
        where.append("e.state=%s")
        args.append(state)
    if status:
        where.append(LIFECYCLE + "=%s")
        args.append(status)
    w = ("WHERE " + " AND ".join(where) + " ") if where else ""
    with db.conn() as c:
        total = c.execute("SELECT count(*) AS n FROM exports e " + w, args).fetchone()["n"]
        rows = c.execute(SELECT + w + "ORDER BY e.id DESC LIMIT %s OFFSET %s", args + [limit, offset]).fetchall()
    return {"total": total, "items": [_row(r) for r in rows]}


@router.get("/status-counts")
def status_counts(mine: bool = True, user=Depends(security.require_user)):
    """How many exports are in each status (for the buttons on the Exports page)."""
    where, args = ("WHERE e.created_by=%s ", [user["id"]]) if mine else ("", [])
    with db.conn() as c:
        rows = c.execute("SELECT " + LIFECYCLE + " AS s, count(*) AS n FROM exports e " + where + "GROUP BY 1", args).fetchall()
    counts = {k: 0 for k in STATUSES}
    for r in rows:
        counts[r["s"]] = r["n"]
    return {"total": sum(counts.values()), "counts": counts}


@router.get("/alerts")
def my_alerts(user=Depends(security.require_user)):
    """The red number on Exports: the person's own clips that were rejected, and their exports that failed."""
    with db.conn() as c:
        r = c.execute("SELECT count(*) FILTER (WHERE e.state='failed') AS failed, count(*) FILTER (WHERE e.state='ready') AS rejected "
                      "FROM exports e WHERE e.created_by=%s AND " + ALERT, (user["id"],)).fetchone()
    return {"count": r["failed"] + r["rejected"], "failed": r["failed"], "rejected": r["rejected"]}


@router.post("/{eid}/ack")
def dismiss_alert(eid: int, request: Request, user=Depends(security.require_editor)):
    """Mark a failure or a rejection as seen, so it stops counting in the red number."""
    with db.conn() as c:
        r = _get(c, eid)
        _owner_or_admin(r, user)
        c.execute("UPDATE exports SET alert_ack_at=now() WHERE id=%s", (eid,))
        audit.log(c, "export.alert_dismissed", user=user, target_type="export", target_id=eid, ip=security.client_ip(request))
    return {"result": "dismissed"}


def _remove_draft(c, r, user, request):
    """Delete one finished draft (the row is locked) and its files. Raises 409 when it is not a plain draft."""
    if r["state"] in ("queued", "running"):
        raise HTTPException(409, "this clip is still being made: cancel it first")
    if r["lifecycle"] != "draft" or r["state"] != "ready":
        raise HTTPException(409, "only drafts can be deleted (this one is %s)" % r["lifecycle"])
    if c.execute("SELECT 1 FROM publications WHERE export_id=%s AND state <> 'cancelled' LIMIT 1", (r["id"],)).fetchone():
        raise HTTPException(409, "this clip has posts on record and cannot be deleted")
    eid = r["id"]
    c.execute("DELETE FROM publications WHERE export_id=%s", (eid,))                       # only cancelled ones are left
    c.execute("UPDATE pending_clips SET export_id=NULL WHERE export_id=%s", (eid,))
    c.execute("UPDATE exports SET superseded_by=NULL WHERE superseded_by=%s", (eid,))
    c.execute("DELETE FROM exports WHERE id=%s", (eid,))
    if r["job_id"]:
        try:
            with c.transaction():
                c.execute("DELETE FROM jobs WHERE id=%s", (r["job_id"],))
        except Exception:
            pass                                                                            # a finished job row may stay; harmless
    audit.log(c, "export.deleted", user=user, target_type="export", target_id=eid, ip=security.client_ip(request),
              detail={"name": r["title"] or r["name"], "created_by": r["created_by"]})
    s = get_settings()
    try:
        if r["output_path"]:
            os.remove(r["output_path"])
    except OSError:
        pass
    shutil.rmtree(str(s.thumbs_dir / str(eid)), ignore_errors=True)


class ClearDraftsIn(BaseModel):
    mine: bool = True


@router.post("/drafts/clear")
def clear_drafts(body: ClearDraftsIn, request: Request, user=Depends(security.require_editor)):
    """Delete every finished draft: the person's own, or (administrators, mine=false) everybody's. Clips still being made are kept."""
    if not body.mine and not security.has_role(user, "admin"):
        raise HTTPException(403, "only an administrator can delete other people's drafts")
    n = skipped = 0
    with db.conn() as c:
        ids = [x["id"] for x in c.execute("SELECT e.id FROM exports e WHERE e.state='ready' AND " + LIFECYCLE + "='draft'" +
                                          (" AND e.created_by=%s" if body.mine else "") + " ORDER BY e.id", [user["id"]] if body.mine else []).fetchall()]
        for eid in ids:
            try:
                with c.transaction():
                    _remove_draft(c, _get(c, eid, lock=True), user, request)
                n += 1
            except HTTPException:
                skipped += 1
    return {"deleted": n, "skipped": skipped}


@router.delete("/{eid}")
def delete_draft(eid: int, request: Request, user=Depends(security.require_editor)):
    """Delete a draft clip (the creator or an administrator). Clips that were submitted, approved, rejected or posted are kept."""
    with db.conn() as c:
        r = _get(c, eid, lock=True)
        _owner_or_admin(r, user)
        _remove_draft(c, r, user, request)
    return {"result": "deleted"}


@router.get("/{eid}")
def get_export(eid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        return _row(_get(c, eid))


def _file(eid, user, request, attachment):
    with db.conn() as c:
        r = _get(c, eid)
        if attachment:
            audit.log(c, "export.downloaded", user=user, target_type="export", target_id=eid, ip=security.client_ip(request))
    if r["state"] != "ready" or not r["output_path"] or not os.path.exists(r["output_path"]):
        raise HTTPException(409, "export is not available (%s)" % r["state"])
    name = (r["title"] or r["name"] or "aircast_export_%d" % eid)
    safe = "".join(ch if ch.isalnum() or ch in "-_ ." else "_" for ch in name)[:80].strip() or "export"
    kw = {"filename": "%s_%s.mp4" % (safe, r["preset"])} if attachment else {}
    return FileResponse(r["output_path"], media_type="video/mp4", **kw)


@router.get("/{eid}/media")
def export_media(eid: int, request: Request, user=Depends(security.require_user)):
    return _file(eid, user, request, False)


@router.get("/{eid}/download")
def export_download(eid: int, request: Request, user=Depends(security.require_user)):
    return _file(eid, user, request, True)


@router.get("/{eid}/local-path")
def export_local_path(eid: int, request: Request, user=Depends(security.require_editor)):
    """The real file path on this computer, for the optional Electron shell to drag into another app
    (e.g. Final Cut Pro). Refused unless the request is from this same computer, since a path is not
    something the ordinary browser UI needs or should see."""
    if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(403, "only available to a local app running on this computer")
    with db.conn() as c:
        r = _get(c, eid)
    if r["state"] != "ready" or not r["output_path"] or not os.path.exists(r["output_path"]):
        raise HTTPException(409, "this export is not ready yet")
    return {"path": r["output_path"], "filename": os.path.basename(r["output_path"])}


@router.post("/{eid}/cancel")
def cancel(eid: int, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = _get(c, eid)
        _owner_or_admin(r, user)
        res = jobs.cancel(c, r["job_id"])
        if res == "cancelled":
            c.execute("UPDATE exports SET state='cancelled', finished_at=now() WHERE id=%s", (eid,))
        audit.log(c, "export.cancel", user=user, target_type="export", target_id=eid, ip=security.client_ip(request), detail={"result": res})
    return {"result": res}


@router.post("/{eid}/retry")
def retry(eid: int, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = _get(c, eid)
        _owner_or_admin(r, user)
        if r["state"] not in ("failed", "cancelled"):
            raise HTTPException(409, "only failed or cancelled exports can be retried")
        if not disk_ok(1.0):
            raise HTTPException(507, "insufficient free disk space")
        if not jobs.retry(c, r["job_id"]):
            raise HTTPException(409, "job cannot be retried")
        c.execute("UPDATE exports SET state='queued', error=NULL, finished_at=NULL WHERE id=%s", (eid,))
        audit.log(c, "export.retry", user=user, target_type="export", target_id=eid, ip=security.client_ip(request))
    return {"result": "queued"}


# ------------------------------------------------------------------------------------------ title / description
class MetaIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=200)
    title: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=5000)


@router.patch("/{eid}/metadata")
def patch_metadata(eid: int, body: MetaIn, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = _get(c, eid, lock=True)
        _owner_or_admin(r, user)
        if r["state"] in ("cancelled", "expired"):
            raise HTTPException(409, "export is %s" % r["state"])
        changed = {}
        for f in ("name", "title", "description"):
            v = getattr(body, f)
            if v is not None and v != (r[f] or ""):
                changed[f] = v
        if not changed:
            return _row(r)
        sets = ", ".join("%s=%%s" % k for k in changed)
        c.execute("UPDATE exports SET %s, metadata_updated_at=now() WHERE id=%%s" % sets, list(changed.values()) + [eid])
        if "title" in changed or "description" in changed:
            _reset_review(c, r, user, "title/description changed", request)
        audit.log(c, "export.metadata_updated", user=user, target_type="export", target_id=eid, ip=security.client_ip(request),
                  detail={k: (v if k == "title" else "(updated)") for k, v in changed.items()})
        return _row(_get(c, eid))


# ------------------------------------------------------------------------------------------ thumbnails
def _thumb_path(r):
    p = r["thumbnail_path"]
    if not p or not os.path.exists(p):
        raise HTTPException(404, "no thumbnail")
    return p


@router.get("/{eid}/thumbnail")
def get_thumbnail(eid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        r = _get(c, eid)
    return FileResponse(_thumb_path(r), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=0, must-revalidate"})


@router.get("/{eid}/thumbnail/candidates/{n}")
def get_candidate(eid: int, n: int, user=Depends(security.require_user)):
    p = thumbs.thumb_dir(eid) / ("cand_%d.jpg" % n)
    if n < 1 or n > 5 or not p.exists():
        raise HTTPException(404, "no such candidate")
    return FileResponse(str(p), media_type="image/jpeg")


def _require_ready(r):
    if r["state"] != "ready" or not r["output_path"] or not os.path.exists(r["output_path"]):
        raise HTTPException(409, "export is not ready")


class FrameIn(BaseModel):
    frame: int = Field(ge=0, description="frame index inside the exported video")


class CandIn(BaseModel):
    index: int = Field(ge=1, le=5)


def _save_current(c, r, user, request, src, source, frame):
    thumbs.set_current_from(src, r["id"])
    p = str(thumbs.thumb_dir(r["id"]) / "current.jpg")
    c.execute("UPDATE exports SET thumbnail_path=%s, thumbnail_source=%s, thumbnail_frame=%s, metadata_updated_at=now() WHERE id=%s",
              (p, source, frame, r["id"]))
    _reset_review(c, r, user, "thumbnail changed", request)
    audit.log(c, "export.thumbnail_set", user=user, target_type="export", target_id=r["id"], ip=security.client_ip(request),
              detail={"source": source, "frame": frame})


@router.post("/{eid}/thumbnail/candidate")
def pick_candidate(eid: int, body: CandIn, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = _get(c, eid, lock=True)
        _owner_or_admin(r, user)
        _require_ready(r)
        p = thumbs.thumb_dir(eid) / ("cand_%d.jpg" % body.index)
        if not p.exists():
            raise HTTPException(404, "no such candidate")
        frame = next((x["frame"] for x in (r["thumbnail_candidates"] or []) if x["index"] == body.index), None)
        _save_current(c, r, user, request, p, "auto", frame)
        return _row(_get(c, eid))


@router.post("/{eid}/thumbnail/frame")
def pick_frame(eid: int, body: FrameIn, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = _get(c, eid, lock=True)
        _owner_or_admin(r, user)
        _require_ready(r)
        lo, hi = r["main_start_frame"], r["main_start_frame"] + r["n_frames"] - 1
        if not (lo <= body.frame <= hi):
            raise HTTPException(422, "frame must be inside the clip (%d..%d); intro/outro frames cannot be used" % (lo, hi))
        tmp = thumbs.thumb_dir(eid) / "pick.jpg"
        try:
            thumbs.extract_frame(r["output_path"], body.frame, Fraction(r["fps_num"], r["fps_den"]), tmp, r["preset"])
        except branding.BrandingError as e:
            raise HTTPException(422, str(e))
        _save_current(c, r, user, request, tmp, "frame", body.frame)
        os.remove(str(tmp))
        return _row(_get(c, eid))


async def save_upload(file: UploadFile, max_bytes: int):
    fd, path = tempfile.mkstemp(prefix="upl_", dir=str(get_settings().tmp_dir))
    size = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = await file.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, "file larger than %d MB" % (max_bytes // (1024 * 1024)))
                out.write(chunk)
    except BaseException:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    return path


@router.post("/{eid}/thumbnail/upload")
async def upload_thumbnail(eid: int, request: Request, file: UploadFile = File(...), user=Depends(security.require_editor)):
    s = get_settings()
    s.ensure_dirs()
    tmp = await save_upload(file, s.max_thumb_mb * 1024 * 1024)
    try:
        with db.conn() as c:
            r = _get(c, eid, lock=True)
            _owner_or_admin(r, user)
            _require_ready(r)
            dest = thumbs.thumb_dir(eid) / "upload.jpg"
            try:
                info = thumbs.from_upload(tmp, r["preset"], str(dest))
            except branding.BrandingError as e:
                raise HTTPException(422, str(e))
            _save_current(c, r, user, request, dest, "upload", None)
            out = _row(_get(c, eid))
        out["upload_info"] = info
        return out
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


# ------------------------------------------------------------------------------------------ review and approval
class SubmitIn(BaseModel):
    audio_video_checked: bool
    thumbnail_checked: bool
    title_checked: bool
    crop_checked: bool = False


class NoteIn(BaseModel):
    note: Optional[str] = Field(default=None, max_length=1000)


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/{eid}/submit")
def submit(eid: int, body: SubmitIn, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = _get(c, eid, lock=True)
        _owner_or_admin(r, user)
        _require_ready(r)
        if r["review_state"] == "submitted":
            raise HTTPException(409, "already submitted for review")
        problems = []
        if not (r["title"] or "").strip():
            problems.append("a title is required")
        if not r["thumbnail_source"]:
            problems.append("a thumbnail is required")
        if not (body.audio_video_checked and body.thumbnail_checked and body.title_checked):
            problems.append("confirm that you checked audio/video, the thumbnail and the title")
        if r["preset"] in ("vertical", "square") and not body.crop_checked:
            problems.append("confirm that you checked the 9:16 crop")
        if problems:
            raise HTTPException(422, {"code": "not_ready_for_review", "message": "; ".join(problems)})
        c.execute("UPDATE exports SET review_state='submitted', review_checklist=%s, submitted_by=%s, submitted_at=now(), "
                  "reviewed_by=NULL, reviewed_at=NULL, review_note=NULL WHERE id=%s",
                  (json.dumps(body.model_dump()), user["id"], eid))
        audit.log(c, "export.submitted", user=user, target_type="export", target_id=eid, ip=security.client_ip(request),
                  detail={"title": r["title"], "checklist": body.model_dump()})
        return _row(_get(c, eid))


@router.post("/{eid}/approve")
def approve(eid: int, body: NoteIn, request: Request, user=Depends(security.require_user)):
    with db.conn() as c:
        r = _get(c, eid, lock=True)
        if r["review_state"] != "submitted":
            raise HTTPException(409, "only submitted exports can be approved")
        own = r["submitted_by"] == user["id"]
        may_own = own and not get_settings().approved_need_different_login
        if own and not may_own:
            raise HTTPException(403, "you cannot approve an export you submitted yourself")
        if not may_own and not security.has_role(user, "admin", "approver"):
            raise HTTPException(403, "insufficient permissions")
        c.execute("UPDATE exports SET review_state='approved', reviewed_by=%s, reviewed_at=now(), review_note=%s WHERE id=%s",
                  (user["id"], body.note, eid))
        audit.log(c, "export.approved", user=user, target_type="export", target_id=eid, ip=security.client_ip(request),
                  detail={"title": r["title"], "note": body.note})
        return _row(_get(c, eid))


@router.post("/{eid}/reject")
def reject(eid: int, body: RejectIn, request: Request, user=Depends(security.require_roles("admin", "approver"))):
    with db.conn() as c:
        r = _get(c, eid, lock=True)
        if r["review_state"] != "submitted":
            raise HTTPException(409, "only submitted exports can be rejected")
        c.execute("UPDATE exports SET review_state='rejected', reviewed_by=%s, reviewed_at=now(), review_note=%s WHERE id=%s",
                  (user["id"], body.reason, eid))
        audit.log(c, "export.rejected", user=user, target_type="export", target_id=eid, ip=security.client_ip(request),
                  detail={"reason": body.reason})
        return _row(_get(c, eid))


@review_router.get("")
def review_queue(state: str = Query("submitted", pattern="^(submitted|approved|rejected)$"), limit: int = Query(50, ge=1, le=200),
                 user=Depends(security.require_roles("admin", "approver"))):
    with db.conn() as c:
        rows = c.execute(SELECT + "WHERE e.state='ready' AND e.review_state=%s ORDER BY e.submitted_at DESC NULLS LAST LIMIT %s", (state, limit)).fetchall()
    return {"items": [_row(r) for r in rows]}
