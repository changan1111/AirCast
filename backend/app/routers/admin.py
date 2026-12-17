import json
import shutil
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import audit, db, security, VERSION
from .. import license as L
from ..config import get_settings
from ..schemas import UserCreateIn, UserPatchIn
from ..services_storage import free_gb

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/status")
def status(user=Depends(security.require_admin)):
    s = get_settings()
    with db.conn() as c:
        sysrows = {r["key"]: dict(r["value"], updated_at=r["updated_at"]) for r in c.execute("SELECT * FROM system_state").fetchall()}
        q = c.execute("SELECT state, count(*) AS n FROM jobs WHERE created_at > now() - interval '7 days' OR state IN ('queued','running') GROUP BY state").fetchall()
        workers = c.execute("SELECT id, kind, hostname, started_at, heartbeat_at, info, heartbeat_at > now() - interval '60 seconds' AS alive FROM workers ORDER BY id").fetchall()
        recs = c.execute("SELECT state, count(*) AS n FROM recordings GROUP BY state").fetchall()
        px = c.execute("SELECT proxy_status, count(*) AS n FROM recordings WHERE state='COMPLETE' GROUP BY proxy_status").fetchall()
        pubs = c.execute("SELECT state, count(*) AS n FROM publications WHERE state IN ('needs_attention','waiting','failed') GROUP BY state").fetchall()
        reauth = c.execute("SELECT count(*) AS n FROM platform_accounts WHERE deleted_at IS NULL AND credential_status IN ('reauth_required','expiring')").fetchone()["n"]
        pubsw = c.execute("SELECT value FROM system_state WHERE key='publishing'").fetchone()
    du = shutil.disk_usage(str(s.data_dir)) if s.data_dir.exists() else None
    return {"version": VERSION, "nas": sysrows.get("nas"), "indexer": sysrows.get("indexer"),
            "jobs": {r["state"]: r["n"] for r in q}, "workers": workers,
            "recordings": {r["state"]: r["n"] for r in recs}, "proxies": {r["proxy_status"]: r["n"] for r in px},
            "disk": {"free_gb": round(du.free / 1024 ** 3, 1), "total_gb": round(du.total / 1024 ** 3, 1),
                     "min_free_gb": s.min_free_gb, "ok": free_gb() >= s.min_free_gb} if du else None,
            "publishing": {"enabled": bool(pubsw and pubsw["value"].get("enabled")), "attention": {r["state"]: r["n"] for r in pubs}, "accounts_need_attention": reauth},
            "settings": {"seek_mode": s.seek_mode, "max_concurrent_ffmpeg": s.max_concurrent_ffmpeg,
                         "stable_seconds": s.stable_seconds, "scan_interval_s": s.scan_interval_s}}


@router.post("/scan")
def scan_now(request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        c.execute("INSERT INTO system_state(key,value) VALUES ('scan_requested','{}') ON CONFLICT (key) DO NOTHING")
        audit.log(c, "admin.scan_requested", user=user, ip=security.client_ip(request))
    return {"ok": True}


@router.get("/users")
def list_users(user=Depends(security.require_admin)):
    with db.conn() as c:
        rows = c.execute("SELECT id, username, display_name, role, roles, is_active, created_at, last_login_at FROM users ORDER BY username").fetchall()
    return {"items": rows}


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, request: Request, user=Depends(security.require_admin)):
    security.check_password_policy(body.password)
    with db.conn() as c:
        L.check_user_slot(c)
        if c.execute("SELECT 1 FROM users WHERE username=%s", (body.username.lower(),)).fetchone():
            raise HTTPException(409, "username already exists")
        u = c.execute("INSERT INTO users(username, display_name, password_hash, role, roles, must_change_password) VALUES (%s,%s,%s,%s,%s,true) RETURNING id",
                      (body.username.lower(), body.display_name, security.hash_password(body.password), body.roles[0], body.roles)).fetchone()
        audit.log(c, "user.created", user=user, target_type="user", target_id=u["id"], ip=security.client_ip(request),
                  detail={"username": body.username.lower(), "roles": body.roles})
    return {"id": u["id"]}


@router.patch("/users/{uid}")
def patch_user(uid: int, body: UserPatchIn, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        t = c.execute("SELECT * FROM users WHERE id=%s", (uid,)).fetchone()
        if not t:
            raise HTTPException(404, "user not found")
        if uid == user["id"] and (body.is_active is False or (body.roles is not None and "admin" not in body.roles)):
            raise HTTPException(409, "you cannot disable or demote your own account")
        detail = {}
        if body.display_name is not None:
            c.execute("UPDATE users SET display_name=%s WHERE id=%s", (body.display_name, uid))
            detail["display_name"] = body.display_name
        if body.is_active is True and not t["is_active"]:
            L.check_user_slot(c)
        if body.roles is not None:
            c.execute("UPDATE users SET roles=%s WHERE id=%s", (body.roles, uid))
            detail["roles"] = body.roles
        if body.is_active is not None:
            c.execute("UPDATE users SET is_active=%s WHERE id=%s", (body.is_active, uid))
            detail["is_active"] = body.is_active
            if not body.is_active:
                c.execute("UPDATE sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (uid,))
        if body.password is not None:
            security.check_password_policy(body.password)
            c.execute("UPDATE users SET password_hash=%s, must_change_password=true WHERE id=%s", (security.hash_password(body.password), uid))
            c.execute("UPDATE sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (uid,))
            detail["password_reset"] = True
        audit.log(c, "user.updated", user=user, target_type="user", target_id=uid, ip=security.client_ip(request), detail=detail)
    return {"ok": True}


@router.get("/audit")
def audit_log(action: Optional[str] = None, username: Optional[str] = None, limit: int = Query(200, ge=1, le=1000),
              offset: int = Query(0, ge=0), user=Depends(security.require_admin)):
    where, args = [], []
    if action:
        where.append("action LIKE %s")
        args.append(action + "%")
    if username:
        where.append("username=%s")
        args.append(username.lower())
    w = ("WHERE " + " AND ".join(where)) if where else ""
    with db.conn() as c:
        rows = c.execute("SELECT id, at, user_id, username, action, target_type, target_id, detail, ip FROM audit_log " + w +
                         " ORDER BY id DESC LIMIT %s OFFSET %s", args + [limit, offset]).fetchall()
    return {"items": rows}
