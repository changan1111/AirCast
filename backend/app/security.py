"""Authentication: Argon2id passwords, server-side sessions (cookie holds a random token, DB holds its hash),
CSRF header for state-changing requests, role checks, login throttling."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response

from . import audit, db
from .config import get_settings

_ph = PasswordHasher()
_DUMMY = _ph.hash("not-a-real-password-for-timing")


def hash_password(pw):
    return _ph.hash(pw)


def verify_password(pw, hashed):
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, InvalidHashError):
        return False


def check_password_policy(pw):
    s = get_settings()
    if len(pw) < s.min_password_length:
        raise HTTPException(422, "password must be at least %d characters" % s.min_password_length)
    if pw.lower() == pw or pw.upper() == pw or not any(ch.isdigit() for ch in pw):
        raise HTTPException(422, "password needs upper and lower case letters and a digit")


def _hash_token(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def client_ip(request: Request):
    return request.client.host if request.client else None


def login_throttled(c, username, ip):
    s = get_settings()
    row = c.execute(
        "SELECT (SELECT count(*) FROM login_attempts WHERE username=%s AND NOT success AND at > now() - make_interval(mins => %s)) AS u,"
        "       (SELECT count(*) FROM login_attempts WHERE ip=%s AND NOT success AND at > now() - make_interval(mins => %s)) AS i",
        (username, s.login_window_minutes, ip, s.login_window_minutes)).fetchone()
    return row["u"] >= s.login_max_failures or row["i"] >= s.login_max_failures * 4


def login(request: Request, response: Response, username, password):
    s = get_settings()
    username = (username or "").strip().lower()
    ip = client_ip(request)
    with db.conn() as c:
        if login_throttled(c, username, ip):
            audit.log(c, "auth.login_blocked", username=username, ip=ip)
            c.commit()          # keep the audit row: raising below would roll the transaction back
            raise HTTPException(429, "too many failed attempts; try again later")
        u = c.execute("SELECT * FROM users WHERE username=%s", (username,)).fetchone()
        ok = False
        if u and u["is_active"]:
            ok = verify_password(password, u["password_hash"])
        else:
            verify_password(password, _DUMMY)     # equalise timing
        c.execute("INSERT INTO login_attempts(username, ip, success) VALUES (%s,%s,%s)", (username, ip, ok))
        if not ok:
            audit.log(c, "auth.login_failed", username=username, ip=ip)
            c.commit()
            raise HTTPException(401, "invalid username or password")
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        c.execute("INSERT INTO sessions(token_hash, user_id, csrf_token, expires_at, ip, user_agent) "
                  "VALUES (%s,%s,%s, now() + make_interval(hours => %s), %s, %s)",
                  (_hash_token(token), u["id"], csrf, s.session_absolute_hours, ip,
                   (request.headers.get("user-agent") or "")[:200]))
        c.execute("UPDATE users SET last_login_at=now() WHERE id=%s", (u["id"],))
        audit.log(c, "auth.login", user=u, ip=ip)
    response.set_cookie(s.cookie_name, token, httponly=True, secure=s.cookie_secure, samesite="strict",
                        max_age=s.session_absolute_hours * 3600, path="/")
    return u, csrf


def logout(request: Request, response: Response, user, session):
    s = get_settings()
    with db.conn() as c:
        c.execute("UPDATE sessions SET revoked_at=now() WHERE id=%s", (session["id"],))
        audit.log(c, "auth.logout", user=user, ip=client_ip(request))
    response.delete_cookie(s.cookie_name, path="/")


def _load_session(request: Request):
    s = get_settings()
    tok = request.cookies.get(s.cookie_name)
    if not tok:
        return None, None
    with db.conn() as c:
        row = c.execute(
            "SELECT s.*, u.username, u.display_name, u.role, u.roles, u.is_active, u.must_change_password "
            "FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash=%s AND s.revoked_at IS NULL AND s.expires_at > now() "
            "AND s.last_seen_at > now() - make_interval(mins => %s)",
            (_hash_token(tok), s.session_idle_minutes)).fetchone()
        if not row or not row["is_active"]:
            return None, None
        c.execute("UPDATE sessions SET last_seen_at=now() WHERE id=%s", (row["id"],))
    user = {"id": row["user_id"], "username": row["username"], "display_name": row["display_name"],
            "role": row["role"], "roles": list(row["roles"]), "must_change_password": row["must_change_password"]}
    return user, row


def current(request: Request):
    user, sess = _load_session(request)
    if not user:
        raise HTTPException(401, "not authenticated")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent, sess["csrf_token"]):
            raise HTTPException(403, "missing or invalid CSRF token")
    request.state.session = sess
    return user


def require_user(user=Depends(current)):
    return user


def has_role(user, *roles):
    """True if the user holds at least one of the given roles."""
    return bool(set(user.get("roles") or [user["role"]]) & set(roles))


def require_roles(*roles):
    def dep(user=Depends(current)):
        if not has_role(user, *roles):
            raise HTTPException(403, "insufficient permissions")
        return user
    return dep


require_admin = require_roles("admin")
require_editor = require_roles("admin", "editor")
