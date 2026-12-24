"""Clips requested while a recording is still being written. They are made from the FINISHED file (never from the growing one)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from .. import audit, db, security
from .. import license as L
from ..config import get_settings
from ..media import timecode as T

router = APIRouter(prefix="/api/pending-clips", tags=["pending-clips"])


class PendingIn(BaseModel):
    recording_id: int
    in_tc: str = Field(max_length=16)
    out_tc: str | None = Field(default=None, max_length=16)
    until_end: bool = False
    preset: str = Field(pattern="^(landscape|vertical|square)$")
    crop_pos: float = Field(default=0.5, ge=0, le=1)
    name: str | None = Field(default=None, max_length=200)
    instant: bool = False        # cut from the live capture as soon as Out has been captured (provisional), instead of waiting for the file to close

    @model_validator(mode="after")
    def _shape(self):
        if not self.until_end and not self.out_tc:
            raise ValueError("give an Out timecode, or choose 'until the recording ends'")
        if self.instant and (self.until_end or not self.out_tc):
            raise ValueError("an instant clip needs an Out timecode: the end of a recording is not known until it ends")
        return self


COLS = ("pc.id, pc.name, pc.recording_id, r.filename AS recording, r.state AS recording_state, pc.in_tc, pc.out_tc, pc.until_end, pc.preset, pc.instant, "
        "pc.state, pc.message, pc.export_id, pc.created_at, pc.resolved_at, pc.created_by, u.display_name AS created_by_name")
FROM = "FROM pending_clips pc JOIN recordings r ON r.id=pc.recording_id JOIN users u ON u.id=pc.created_by "


@router.post("", status_code=201)
def create(body: PendingIn, request: Request, user=Depends(security.require_editor), _lic=Depends(L.require_licensed)):
    for label, tc in (("In", body.in_tc), ("Out", body.out_tc)):
        if tc:
            try:
                T.parse_tc(tc)
            except ValueError:
                raise HTTPException(422, "%s is not a timecode (use HH:MM:SS:FF)" % label)
    with db.conn() as c:
        r = c.execute("SELECT id, state, filename, live_selected FROM recordings WHERE id=%s", (body.recording_id,)).fetchone()
        if not r:
            raise HTTPException(404, "recording not found")
        if r["state"] == "COMPLETE":
            raise HTTPException(409, "this recording is already finished: open it in the editor instead")
        if r["state"] != "UNSTABLE":
            raise HTTPException(409, "this recording cannot be used (%s)" % r["state"])
        if body.instant and not get_settings().live_record_all and not r["live_selected"]:
            raise HTTPException(409, "start live recording for this file first: an instant clip is cut from the live capture")
        p = c.execute("INSERT INTO pending_clips(created_by, name, recording_id, in_tc, out_tc, until_end, preset, crop_pos, instant, message) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (user["id"], body.name, body.recording_id, body.in_tc.strip(), (body.out_tc or "").strip() or None, body.until_end,
                       body.preset, body.crop_pos, body.instant,
                       "Waiting for the live capture to reach Out" if body.instant else "Waiting for the recording to finish")).fetchone()
        audit.log(c, "pending.requested", user=user, target_type="pending_clip", target_id=p["id"], ip=security.client_ip(request),
                  detail={"recording": r["filename"], "in": body.in_tc, "out": body.out_tc, "until_end": body.until_end, "instant": body.instant})
        return dict(c.execute("SELECT %s %sWHERE pc.id=%%s" % (COLS, FROM), (p["id"],)).fetchone())


@router.get("")
def list_pending(mine: bool = True, user=Depends(security.require_user)):
    with db.conn() as c:
        if mine and not security.has_role(user, "admin"):
            rows = c.execute("SELECT %s %sWHERE pc.created_by=%%s ORDER BY pc.id DESC LIMIT 100" % (COLS, FROM), (user["id"],)).fetchall()
        else:
            rows = c.execute("SELECT %s %sORDER BY pc.id DESC LIMIT 100" % (COLS, FROM)).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/{pid}/cancel")
def cancel(pid: int, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        p = c.execute("SELECT id, created_by, state FROM pending_clips WHERE id=%s FOR UPDATE", (pid,)).fetchone()
        if not p:
            raise HTTPException(404, "not found")
        if not security.has_role(user, "admin") and p["created_by"] != user["id"]:
            raise HTTPException(403, "only the requester or an administrator can do this")
        if p["state"] != "waiting":
            raise HTTPException(409, "this request is already %s" % p["state"])
        c.execute("UPDATE pending_clips SET state='cancelled', message='Cancelled', resolved_at=now() WHERE id=%s", (pid,))
        audit.log(c, "pending.cancelled", user=user, target_type="pending_clip", target_id=pid, ip=security.client_ip(request))
    return {"result": "cancelled"}
