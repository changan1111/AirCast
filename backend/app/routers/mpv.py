"""In/Out marks from the editor's mpv player.

* Token endpoints (browser session, editor/admin): make, list and revoke my personal mpv tokens.
* POST /api/mpv/pieces (Bearer token, NO cookie, no CSRF): the mpv script sends the file path and the In/Out TIMES; this server turns
  them into frame numbers (media/mpvmarks.py) and stages them for that editor and recording. A new send REPLACES the staged list.
* GET/DELETE /api/recordings/{id}/pieces (browser session): the editor screen reads the staged pieces, shaped like its own `Piece`,
  and offers to add them to the clip. Exports are NOT touched: they still take pieces from the editor exactly as before.
"""
import hashlib
import math
import os
import secrets
import time
from collections import defaultdict, deque
from fractions import Fraction
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from .. import audit, db, security
from .. import services_chains as chains
from ..config import get_settings
from ..media import mpvmarks as MM
from ..media import timecode as T

router = APIRouter(prefix="/api/mpv", tags=["mpv"])
rec_router = APIRouter(prefix="/api/recordings", tags=["mpv"])

TOKEN_PREFIX = "acm_"
MAX_ACTIVE_TOKENS = 10


def _hash(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


# ---------------------------------------------------------------------------------------------- token auth (no cookie, no CSRF)
_hits = defaultdict(deque)          # token id -> times of its recent requests (this process)


def _rate_ok(token_id, limit, now=None):
    now = time.monotonic() if now is None else now
    q = _hits[token_id]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def token_user(request: Request):
    """The editor a Bearer token belongs to. Cookies are ignored on purpose. 401 for a missing, unknown or revoked token."""
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        raise HTTPException(401, "token invalid: no token was sent. Make one in AirCast (user menu > My mpv token)")
    tok = h[7:].strip()
    if not tok.startswith(TOKEN_PREFIX) or len(tok) > 200:
        raise HTTPException(401, "token invalid")
    with db.conn() as c:
        row = c.execute(
            "SELECT t.id AS token_id, t.scope, u.id, u.username, u.display_name, u.role, u.roles, u.is_active "
            "FROM api_tokens t JOIN users u ON u.id = t.user_id WHERE t.token_hash=%s AND t.revoked_at IS NULL", (_hash(tok),)).fetchone()
        if not row or not row["is_active"]:
            raise HTTPException(401, "token invalid or revoked. Make a new one in AirCast (user menu > My mpv token)")
        if row["scope"] != "marks":
            raise HTTPException(403, "this token cannot send marks")
        user = {"id": row["id"], "username": row["username"], "display_name": row["display_name"], "role": row["role"],
                "roles": list(row["roles"] or [row["role"]]), "token_id": row["token_id"]}
        if not security.has_role(user, "admin", "editor"):
            raise HTTPException(403, "insufficient permissions")
        c.execute("UPDATE api_tokens SET last_used_at=now() WHERE id=%s AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')",
                  (row["token_id"],))
    if not _rate_ok(user["token_id"], get_settings().mpv_rate_per_minute):
        raise HTTPException(429, "too many requests from this token; wait a minute")
    return user


# ---------------------------------------------------------------------------------------------- my tokens (browser session)
class TokenIn(BaseModel):
    label: str = Field(default="", max_length=80)


@router.post("/tokens", status_code=201)
def create_token(body: TokenIn, request: Request, user=Depends(security.require_editor)):
    """Make a personal mpv token. The token itself is in this answer ONCE; only its hash is kept."""
    with db.conn() as c:
        n = c.execute("SELECT count(*) AS n FROM api_tokens WHERE user_id=%s AND revoked_at IS NULL", (user["id"],)).fetchone()["n"]
        if n >= MAX_ACTIVE_TOKENS:
            raise HTTPException(409, "you already have %d tokens. Revoke one you no longer use" % MAX_ACTIVE_TOKENS)
        tok = TOKEN_PREFIX + secrets.token_urlsafe(32)
        r = c.execute("INSERT INTO api_tokens(user_id, token_hash, label) VALUES (%s,%s,%s) RETURNING id, created_at",
                      (user["id"], _hash(tok), body.label.strip())).fetchone()
        audit.log(c, "mpv.token_created", user=user, target_type="api_token", target_id=r["id"], detail={"label": body.label.strip()},
                  ip=security.client_ip(request))
    return {"id": r["id"], "label": body.label.strip(), "token": tok, "created_at": r["created_at"],
            "note": "Copy this token now. It is not shown again."}


@router.get("/tokens")
def list_tokens(user=Depends(security.require_editor)):
    with db.conn() as c:
        rows = c.execute("SELECT id, label, scope, created_at, last_used_at, revoked_at FROM api_tokens WHERE user_id=%s "
                         "ORDER BY revoked_at IS NOT NULL, created_at DESC", (user["id"],)).fetchall()
    return {"items": rows}


@router.delete("/tokens/{tid}")
def revoke_token(tid: int, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        r = c.execute("UPDATE api_tokens SET revoked_at=now() WHERE id=%s AND user_id=%s AND revoked_at IS NULL RETURNING id",
                      (tid, user["id"])).fetchone()
        if not r:
            raise HTTPException(404, "token not found (or already revoked)")
        audit.log(c, "mpv.token_revoked", user=user, target_type="api_token", target_id=tid, ip=security.client_ip(request))
    return {"revoked": tid}


# ---------------------------------------------------------------------------------------------- staged pieces: shape
def _chain_start(c, rec):
    """Where this recording's first frame sits on the editor's timeline (the chunk's `start`), exactly as the editor sees it."""
    try:
        ctx = chains.build(c, rec)
    except ValueError as e:
        raise HTTPException(409, "recording is not complete (%s)" % e)
    ch = next((x for x in chains.describe(ctx)["chunks"] if x["recording_id"] == rec["id"]), None)
    if ch is None or ch["start"] is None:
        raise HTTPException(409, "this recording cannot be placed on the timeline")
    return int(ch["start"])


def _piece_json(rec, row, start):
    fps = Fraction(rec["fps_num"], rec["fps_den"])
    a, b = start + int(row["file_in_frame"]), start + int(row["file_out_frame"])          # b is EXCLUSIVE
    drop = bool(rec["tc_drop"])
    return {"id": row["id"], "position": row["position"], "recording_id": rec["id"], "filename": rec["filename"],
            "in_frame": a, "out_frame": b, "n_frames": b - a,
            "in_tc": T.frames_to_tc(a, fps, drop), "out_tc": T.frames_to_tc(b - 1, fps, drop),
            "fps": "%d/%d" % (rec["fps_num"], rec["fps_den"]), "length_s": float((b - a) / fps),
            "file_in_frame": int(row["file_in_frame"]), "file_out_frame": int(row["file_out_frame"]), "source": row["source"]}


# ---------------------------------------------------------------------------------------------- POST /api/mpv/pieces
class SendIn(BaseModel):
    """Deliberately lenient: every problem is reported in plain words by the code below, not as a schema error."""
    path: str = ""
    fps: Optional[float] = None
    duration: Optional[float] = None       # the length mpv reports (a check that the right file is open; only ever a warning)
    origin: Optional[float] = None         # where mpv put the first picture (subtracted from `duration`)
    client: Optional[str] = None           # the script's version, for the audit log
    pieces: List[dict] = []

    @field_validator("pieces", mode="before")
    @classmethod
    def _empty_means_none(cls, v):
        # mpv's JSON writer may turn an empty Lua list into {} (an empty object): that still means "no pieces"
        return [] if v is None or (isinstance(v, dict) and not v) else v

    @field_validator("path", mode="before")
    @classmethod
    def _path_text(cls, v):
        return "" if v is None else v


def _find_recording(c, s, path):
    try:
        cands = MM.candidate_rel_paths(path, s.nas_root, s.mpv_path_map)
    except MM.MarkError as e:
        raise HTTPException(422, str(e))
    # FOR UPDATE: two sends for the same recording at the same moment (a key pressed twice, two PCs on one token) queue up
    # instead of racing on the (recording, user, position) key and failing with a server error
    rows = c.execute("SELECT * FROM recordings WHERE rel_path = ANY(%s) ORDER BY id FOR UPDATE", (cands,)).fetchall()
    if rows:
        return rows[0]
    on_nas = False
    for rel in cands:
        try:
            on_nas = on_nas or os.path.isfile(os.path.join(str(s.nas_root), rel))
        except OSError:
            pass
    if on_nas and s.manual_mode:
        raise HTTPException(409, "not indexed yet: tick it in Recordings > Today's files")
    if on_nas:
        raise HTTPException(409, "not indexed yet: AirCast has not picked this file up. Wait a minute, or pull it in from Recordings")
    raise HTTPException(404, "file not found in AirCast: %s" % os.path.basename(cands[0]))


@router.post("/pieces")
def send_pieces(body: SendIn, request: Request, user=Depends(token_user)):
    """REPLACE this editor's staged pieces for the recording that `path` points to (an empty list clears them)."""
    s = get_settings()
    if len(body.pieces) > MM.MAX_STAGED:
        raise HTTPException(422, "too many pieces (%d). One send can hold %d" % (len(body.pieces), MM.MAX_STAGED))
    with db.conn() as c:
        rec = _find_recording(c, s, body.path)
        if rec["state"] != "COMPLETE" or not rec["n_frames"] or not rec["fps_num"]:
            raise HTTPException(409, "recording not finished yet (%s). Try again when AirCast shows it as complete" % rec["state"])
        ext = os.path.splitext(rec["filename"])[1]
        if not MM.accuracy_allowed(rec["codec"], ext, s.mpv_refuse_types):
            raise HTTPException(422, "marks from mpv are not accepted for this file type (%s): frame-exactness is not proven. Mark it in the AirCast editor instead"
                                % (ext.lstrip(".") + "/" + (rec["codec"] or "?")))
        fps = Fraction(rec["fps_num"], rec["fps_den"])
        warnings = []
        if MM.fps_mismatch(body.fps, fps):
            warnings.append("frame rate mismatch: mpv reported %.3f, the file is %.3f. Check that mpv has the right file open; the file's rate was used"
                            % (body.fps, float(fps)))
        finite = lambda x: x is not None and math.isfinite(x)
        if finite(body.duration) and rec["duration_s"]:
            mine = body.duration - (body.origin if finite(body.origin) else 0.0)
            if abs(mine - float(rec["duration_s"])) > max(1.0, 0.01 * float(rec["duration_s"])):
                warnings.append("the player's length (%.1f s) differs from the file's length (%.1f s): check that mpv has the right file open"
                                % (mine, float(rec["duration_s"])))
        try:
            frames = MM.convert_pieces(body.pieces, fps, rec["n_frames"])
        except MM.MarkError as e:
            raise HTTPException(422, str(e))
        start = _chain_start(c, rec)
        c.execute("DELETE FROM recording_pieces WHERE recording_id=%s AND user_id=%s", (rec["id"], user["id"]))
        saved = []
        for pos, (a, b) in enumerate(frames, start=1):
            row = c.execute(
                "INSERT INTO recording_pieces(recording_id, user_id, position, in_frame, out_frame, file_in_frame, file_out_frame, generation, source) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'mpv') RETURNING id, position, source",
                (rec["id"], user["id"], pos, start + a, start + b, a, b, rec["generation"])).fetchone()
            row = dict(row, file_in_frame=a, file_out_frame=b)
            saved.append(_piece_json(rec, row, start))
        audit.log(c, "mpv.pieces_sent", user=user, target_type="recording", target_id=rec["id"],
                  detail={"count": len(saved), "frames": [[p["in_frame"], p["out_frame"]] for p in saved], "warnings": warnings, "client": (body.client or "")[:120],
                          "token_id": user["token_id"]}, ip=security.client_ip(request))
    n = len(saved)
    msg = ("Cleared the pieces for %s" % rec["filename"]) if n == 0 else "Sent %d piece%s to AirCast" % (n, "" if n == 1 else "s")
    return {"recording_id": rec["id"], "filename": rec["filename"], "count": n, "pieces": saved, "warnings": warnings, "message": msg}


# ---------------------------------------------------------------------------------------------- staged pieces for the editor screen
def _my_rows(c, rid, uid):
    return c.execute("SELECT * FROM recording_pieces WHERE recording_id=%s AND user_id=%s ORDER BY position", (rid, uid)).fetchall()


@rec_router.get("/{rid}/pieces")
def staged_pieces(rid: int, user=Depends(security.require_editor)):
    """The pieces this editor sent from mpv for this recording, shaped like the editor's `Piece` (plus id/position/source).
    Frames are recomputed from the file's own frame numbers on the CURRENT timeline. If the file was replaced since, they are
    dropped (never trusted): `stale` says how many."""
    s = get_settings()
    with db.conn() as c:
        rec = c.execute("SELECT * FROM recordings WHERE id=%s", (rid,)).fetchone()
        if not rec:
            raise HTTPException(404, "recording not found")
        rows = _my_rows(c, rid, user["id"])
        good = [r for r in rows if r["generation"] == rec["generation"]]
        items = []
        if good:
            start = _chain_start(c, rec)
            items = [_piece_json(rec, r, start) for r in good]
    return {"items": items, "stale": len(rows) - len(good), "max_pieces": s.max_pieces}


@rec_router.delete("/{rid}/pieces")
def clear_staged(rid: int, request: Request, ids: Optional[str] = Query(None, pattern=r"^\d+(,\d+){0,99}$"),
                 user=Depends(security.require_editor)):
    """Clear my staged pieces for this recording. With ?ids=1,2,3 only those (used when only some fitted into the clip)."""
    with db.conn() as c:
        if ids:
            idl = [int(x) for x in ids.split(",")]
            n = c.execute("DELETE FROM recording_pieces WHERE recording_id=%s AND user_id=%s AND id = ANY(%s)", (rid, user["id"], idl)).rowcount
        else:
            n = c.execute("DELETE FROM recording_pieces WHERE recording_id=%s AND user_id=%s", (rid, user["id"])).rowcount
        audit.log(c, "mpv.pieces_cleared", user=user, target_type="recording", target_id=rid, detail={"count": n}, ip=security.client_ip(request))
    return {"cleared": n}
