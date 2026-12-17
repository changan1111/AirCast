"""Credentials: encrypted storage, automatic refresh (with a row lock: X refresh tokens are single-use), OAuth connect flows.

Client IDs/secrets come from the environment. Tokens are stored Fernet-encrypted; the key is not in the database.
"""
import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from .. import crypto, db
from ..config import get_settings
from .base import json_of, request
from .errors import Invalid, Rejected, TokenExpired, Transient

REFRESH_MARGIN = timedelta(seconds=120)
EXPIRING_SOON = timedelta(days=7)


def _now():
    return datetime.now(timezone.utc)


def parse_ts(v):
    if not v:
        return None
    return datetime.fromisoformat(v) if isinstance(v, str) else v


def provider_cfg(platform):
    s = get_settings()
    v = s.graph_version
    return {
        "youtube": {"auth_url": "https://accounts.google.com/o/oauth2/v2/auth", "token_url": "https://oauth2.googleapis.com/token",
                    "client_id": s.google_client_id, "client_secret": s.google_client_secret, "pkce": True, "basic": False,
                    "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
                    "extra": {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}},
        "x": {"auth_url": "https://x.com/i/oauth2/authorize", "token_url": "https://api.x.com/2/oauth2/token",
              "client_id": s.x_client_id, "client_secret": s.x_client_secret, "pkce": True, "basic": True,
              "scope": "tweet.read tweet.write users.read media.write offline.access", "extra": {}},
        "meta": {"auth_url": "https://www.facebook.com/%s/dialog/oauth" % v, "token_url": "https://graph.facebook.com/%s/oauth/access_token" % v,
                 "client_id": s.meta_app_id, "client_secret": s.meta_app_secret, "pkce": False, "basic": False,
                 "scope": "pages_show_list,pages_read_engagement,pages_manage_posts,instagram_basic,instagram_content_publish"
                          + (",read_insights,instagram_manage_insights" if s.meta_analytics else ""), "extra": {}},
    }[platform]


def oauth_family(platform):
    return "meta" if platform in ("facebook", "instagram", "meta") else platform


def redirect_uri(family):
    return "%s/api/admin/publishing/oauth/%s/callback" % (get_settings().public_base_url.rstrip("/"), family)


# ---------------------------------------------------------------------------------------- stored credentials
def load(account_id):
    with db.conn() as c:
        row = c.execute("SELECT credentials_enc FROM platform_accounts WHERE id=%s AND deleted_at IS NULL", (account_id,)).fetchone()
    if not row or not row["credentials_enc"]:
        raise TokenExpired("no stored credentials for this account")
    return crypto.decrypt_json(row["credentials_enc"])


def store(c, account_id, creds, status="ok", detail=None):
    exp = parse_ts(creds.get("expires_at"))
    c.execute("UPDATE platform_accounts SET credentials_enc=%s, token_expires_at=%s, credential_status=%s, status_detail=%s, last_ok_at=now() WHERE id=%s",
              (crypto.encrypt_json(creds), exp, status, detail, account_id))


def set_status(account_id, status, detail):
    with db.conn() as c:
        c.execute("UPDATE platform_accounts SET credential_status=%s, status_detail=%s, last_checked_at=now() WHERE id=%s", (status, detail[:300], account_id))


def expiry_status(creds):
    exp = parse_ts(creds.get("expires_at"))
    if exp is None or creds.get("refresh_token"):
        return "ok"
    return "expiring" if exp - _now() < EXPIRING_SOON else "ok"


class TokenProvider:
    def __init__(self, account, http):
        self.account, self.http, self._cache = account, http, None

    def access(self):
        creds = self._cache or load(self.account["id"])
        exp = parse_ts(creds.get("expires_at"))
        if exp and exp - _now() < REFRESH_MARGIN:
            if not creds.get("refresh_token"):
                raise TokenExpired("access token expired and this account has no refresh token; reconnect it")
            creds = self.refresh()
        self._cache = creds
        return creds["access_token"]

    def refresh(self):
        """Refresh under a row lock so two workers never spend the same single-use refresh token."""
        fam = oauth_family(self.account["platform"])
        pc = provider_cfg(fam)
        with db.conn() as c:
            row = c.execute("SELECT credentials_enc FROM platform_accounts WHERE id=%s FOR UPDATE", (self.account["id"],)).fetchone()
            creds = crypto.decrypt_json(row["credentials_enc"])
            exp = parse_ts(creds.get("expires_at"))
            if self._cache and creds.get("access_token") != self._cache.get("access_token"):
                self._cache = creds           # someone else already refreshed
                if not exp or exp - _now() >= REFRESH_MARGIN:
                    return creds
            if not creds.get("refresh_token"):
                raise TokenExpired("no refresh token stored; reconnect the account")
            data = {"grant_type": "refresh_token", "refresh_token": creds["refresh_token"], "client_id": pc["client_id"]}
            kw = {"data": data}
            if pc["basic"]:
                kw["auth"] = (pc["client_id"], pc["client_secret"])
            elif pc["client_secret"]:
                data["client_secret"] = pc["client_secret"]
            try:
                r = self.http.post(pc["token_url"], **kw)
            except Exception as e:
                raise Transient("token refresh network error: %s" % type(e).__name__)
            if r.status_code >= 500:
                raise Transient("token endpoint error %d" % r.status_code)
            if r.status_code >= 400:
                raise TokenExpired("the platform refused to refresh the token (%d): the account must be reconnected" % r.status_code)
            j = r.json()
            creds["access_token"] = j["access_token"]
            if j.get("refresh_token"):
                creds["refresh_token"] = j["refresh_token"]          # X rotates refresh tokens
            creds["expires_at"] = (_now() + timedelta(seconds=int(j.get("expires_in", 3600)))).isoformat()
            store(c, self.account["id"], creds)
            self._cache = creds
            return creds


# ---------------------------------------------------------------------------------------- connect flows
def pkce_pair():
    v = secrets.token_urlsafe(64)
    ch = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
    return v, ch


def auth_url(family, state, challenge):
    pc = provider_cfg(family)
    if not pc["client_id"]:
        raise Invalid("OAuth client id for %s is not configured on the server (see docs/PUBLISHING.md)" % family)
    q = {"client_id": pc["client_id"], "redirect_uri": redirect_uri(family), "response_type": "code", "scope": pc["scope"], "state": state}
    if pc["pkce"]:
        q.update({"code_challenge": challenge, "code_challenge_method": "S256"})
    q.update(pc["extra"])
    return pc["auth_url"] + "?" + urlencode(q)


def exchange_code(http, family, code, verifier):
    pc = provider_cfg(family)
    if family == "meta":
        r = http.get(pc["token_url"], params={"client_id": pc["client_id"], "client_secret": pc["client_secret"], "redirect_uri": redirect_uri(family), "code": code})
        if r.status_code >= 400:
            raise Rejected("Meta rejected the authorisation code: %s" % r.text[:200])
        short = r.json()["access_token"]
        r = http.get(pc["token_url"], params={"grant_type": "fb_exchange_token", "client_id": pc["client_id"], "client_secret": pc["client_secret"], "fb_exchange_token": short})
        if r.status_code >= 400:
            raise Rejected("Meta rejected the long-lived token exchange: %s" % r.text[:200])
        return {"access_token": r.json()["access_token"]}
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(family), "client_id": pc["client_id"], "code_verifier": verifier}
    kw = {"data": data}
    if pc["basic"]:
        kw["auth"] = (pc["client_id"], pc["client_secret"])
    else:
        data["client_secret"] = pc["client_secret"]
    r = http.post(pc["token_url"], **kw)
    if r.status_code >= 400:
        raise Rejected("%s rejected the authorisation code: %s" % (family, r.text[:200]))
    j = r.json()
    out = {"access_token": j["access_token"], "refresh_token": j.get("refresh_token"), "scopes": j.get("scope")}
    out["expires_at"] = (_now() + timedelta(seconds=int(j.get("expires_in", 3600)))).isoformat()
    return out


def meta_pages(http, user_token):
    """Pages (with page tokens) and linked Instagram professional accounts for the person who authorised."""
    s = get_settings()
    r = http.get("https://graph.facebook.com/%s/me/accounts" % s.graph_version,
                 params={"fields": "id,name,access_token,instagram_business_account{id,username}", "limit": 100, "access_token": user_token})
    if r.status_code >= 400:
        raise Rejected("could not list Facebook Pages: %s" % r.text[:200])
    return r.json().get("data", [])
