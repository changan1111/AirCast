"""Shared notes on moments in a recording. A marker never cuts or changes anything."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import db, security

router = APIRouter(prefix="/api/markers", tags=["markers"])


class MarkerIn(BaseModel):
    recording_id: int
    tc: str = Field(pattern=r"^\d{2}:\d{2}:\d{2}[:;]\d{2}$")
    note: str = Field(default="", max_length=200)


@router.get("")
def list_markers(recording_id: int, user=Depends(security.require_user)):
    with db.conn() as c:
        rows = c.execute("SELECT m.id, m.tc, m.note, m.created_by, u.display_name AS by_name FROM live_markers m "
                         "JOIN users u ON u.id=m.created_by WHERE m.recording_id=%s ORDER BY m.id DESC LIMIT 200",
                         (recording_id,)).fetchall()
    return {"items": rows}


@router.post("", status_code=201)
def add_marker(body: MarkerIn, user=Depends(security.require_editor)):
    with db.conn() as c:
        if not c.execute("SELECT 1 FROM recordings WHERE id=%s", (body.recording_id,)).fetchone():
            raise HTTPException(404, "recording not found")
        return c.execute("INSERT INTO live_markers(recording_id, tc, note, created_by) VALUES (%s,%s,%s,%s) RETURNING id",
                         (body.recording_id, body.tc, body.note.strip(), user["id"])).fetchone()


@router.delete("/{mid}")
def delete_marker(mid: int, user=Depends(security.require_editor)):
    with db.conn() as c:
        row = c.execute("DELETE FROM live_markers WHERE id=%s AND (created_by=%s OR %s) RETURNING id",
                        (mid, user["id"], security.has_role(user, "admin"))).fetchone()
    if not row:
        raise HTTPException(404, "marker not found, or it belongs to someone else")
    return {"ok": True}
