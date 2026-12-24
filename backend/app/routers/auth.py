from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .. import audit, db, security
from ..config import get_settings
from ..schemas import LoginIn, PasswordChangeIn

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _user_out(u):
    return {"id": u["id"], "username": u["username"], "display_name": u["display_name"], "role": u["role"], "roles": list(u["roles"]),
            "must_change_password": u.get("must_change_password", False),
            "approve_own": not get_settings().approved_need_different_login}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    u, csrf = security.login(request, response, body.username, body.password)
    return {"user": _user_out(u), "csrf_token": csrf}


@router.post("/logout")
def logout(request: Request, response: Response, user=Depends(security.require_user)):
    security.logout(request, response, user, request.state.session)
    return {"ok": True}


@router.get("/me")
def me(request: Request, user=Depends(security.require_user)):
    return {"user": _user_out(user), "csrf_token": request.state.session["csrf_token"]}


@router.post("/change-password")
def change_password(body: PasswordChangeIn, request: Request, user=Depends(security.require_user)):
    security.check_password_policy(body.new_password)
    with db.conn() as c:
        row = c.execute("SELECT password_hash FROM users WHERE id=%s", (user["id"],)).fetchone()
        if not security.verify_password(body.current_password, row["password_hash"]):
            raise HTTPException(403, "current password is incorrect")
        c.execute("UPDATE users SET password_hash=%s, must_change_password=false WHERE id=%s",
                  (security.hash_password(body.new_password), user["id"]))
        # revoke every other session of this user
        c.execute("UPDATE sessions SET revoked_at=now() WHERE user_id=%s AND id<>%s AND revoked_at IS NULL",
                  (user["id"], request.state.session["id"]))
        audit.log(c, "auth.password_changed", user=user, ip=security.client_ip(request))
    return {"ok": True}
