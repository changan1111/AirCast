"""Publishing API: targets, publish, status, retry/cancel/resolve (approver/admin) + administration of switches and accounts."""
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator

from .. import audit, crypto, db, security
from .. import license as L
from .. import services_jobs as jobs
from ..config import get_settings
from ..publishing import oauth, publisher, rules
from ..publishing.base import Ctx, Issue
from ..publishing.errors import PublishError
from ..publishing.registry import PLATFORMS, adapter

router = APIRouter(prefix="/api", tags=["publishing"])
admin_router = APIRouter(prefix="/api/admin/publishing", tags=["publishing-admin"])
require_publisher = security.require_roles("admin", "approver")

PUB_SELECT = ("SELECT p.*, a.label AS account_label, a.external_name AS account_name, u.display_name AS requested_by_name, "
              "lm.views AS m_views, lm.likes AS m_likes, lm.comments AS m_comments, lm.shares AS m_shares, lm.saves AS m_saves, lm.reach AS m_reach, "
              "lm.fetched_at AS m_fetched_at "
              "FROM publications p JOIN platform_accounts a ON a.id=p.account_id LEFT JOIN users u ON u.id=p.requested_by "
              "LEFT JOIN publication_latest_metrics lm ON lm.publication_id=p.id ")


def _pub_out(r):
    r = dict(r)
    sd = dict(r.get("state_data") or {})
    r["progress_steps"] = [k for k in ("video_id", "container_id", "media_id", "session_uri", "uploaded", "finished", "tweet_id", "thumbnail_done") if sd.get(k)]
    r.pop("state_data", None)
    sa = r.get("scheduled_at")
    r["scheduled"] = bool(sa and r["state"] == "queued" and sa > datetime.now(timezone.utc))     # waiting for its time (not yet started)
    mk = ("views", "likes", "comments", "shares", "saves", "reach")
    r["metrics"] = {k: r.pop("m_" + k, None) for k in mk} | {"fetched_at": r.pop("m_fetched_at", None)}
    return r


def check_schedule(when):
    """A scheduled time must carry a time zone, be a little ahead and not absurdly far ahead. Returns it in UTC."""
    s = get_settings()
    if when.tzinfo is None:
        raise HTTPException(422, "the scheduled time must include its time zone")
    now = datetime.now(timezone.utc)
    if when < now + timedelta(seconds=s.schedule_min_lead_s):
        raise HTTPException(422, {"code": "schedule_too_soon", "message": "choose a time at least %d minute(s) from now" % max(1, s.schedule_min_lead_s // 60)})
    if when > now + timedelta(days=s.schedule_max_days):
        raise HTTPException(422, {"code": "schedule_too_far", "message": "scheduled posts can be at most %d days ahead" % s.schedule_max_days})
    return when.astimezone(timezone.utc)


def _global_enabled(c):
    r = c.execute("SELECT value FROM system_state WHERE key='publishing'").fetchone()
    return bool(r and r["value"].get("enabled"))


def _known_cfg(platform, cfg, what):
    """Only documented keys with the right type may be configured (typos would silently do nothing)."""
    base = rules.DEFAULTS[platform]
    out = {}
    for k, v in (cfg or {}).items():
        if k.startswith("_") and what == "test":
            out[k] = v
            continue
        if k not in base:
            raise HTTPException(422, "unknown setting '%s' for %s" % (k, platform))
        want = type(base[k])
        if want is bool and not isinstance(v, bool) or want in (int, float) and (isinstance(v, bool) or not isinstance(v, (int, float))) or want is str and not isinstance(v, str):
            raise HTTPException(422, "setting '%s' must be %s" % (k, want.__name__))
        out[k] = v
    if platform == "youtube" and out.get("privacy", "private") not in ("private", "unlisted", "public"):
        raise HTTPException(422, "privacy must be private, unlisted or public")
    return out


# ============================================================================================== user-facing
@router.get("/publishing/targets")
def targets(user=Depends(security.require_user)):
    with db.conn() as c:
        enabled = _global_enabled(c)
        plats = c.execute("SELECT * FROM publishing_platforms ORDER BY platform").fetchall()
        accs = c.execute("SELECT id, platform, label, external_name, enabled, credential_status, status_detail, config FROM platform_accounts WHERE deleted_at IS NULL ORDER BY platform, label").fetchall()
    out = []
    for p in plats:
        eff = rules.effective(p["platform"], p["config"], {})
        out.append({"platform": p["platform"], "mode": p["mode"] if enabled else "off", "configured_mode": p["mode"],
                    "default_privacy": eff.get("privacy"),
                    "accounts": [{k: a[k] for k in ("id", "label", "external_name", "enabled", "credential_status", "status_detail")} | {"privacy": rules.effective(p["platform"], p["config"], a["config"]).get("privacy")}
                                 for a in accs if a["platform"] == p["platform"]]})
    return {"enabled": enabled, "platforms": out}


class Target(BaseModel):
    account_id: int
    title: Optional[str] = Field(default=None, max_length=300)
    description: Optional[str] = Field(default=None, max_length=5000)
    privacy: Optional[str] = Field(default=None, pattern="^(private|unlisted|public)$")


class PublishIn(BaseModel):
    targets: list[Target] = Field(min_length=1, max_length=8)
    scheduled_at: Optional[datetime] = None          # omitted = post now; otherwise a moment WITH a time zone (the browser sends UTC)

    @field_validator("scheduled_at")
    @classmethod
    def _tz(cls, v):
        if v is not None and v.tzinfo is None:
            raise ValueError("the scheduled time must include its time zone")
        return v


def _plan(c, ex, body):
    """Validate every target; returns (plans, problems). Nothing is written."""
    enabled = _global_enabled(c)
    plans, problems = [], []
    seen = set()
    for t in body.targets:
        acc = c.execute("SELECT * FROM platform_accounts WHERE id=%s AND deleted_at IS NULL", (t.account_id,)).fetchone()
        if not acc or t.account_id in seen:
            problems.append({"account_id": t.account_id, "code": "unknown_account", "message": "account not found (or listed twice)"})
            continue
        seen.add(t.account_id)
        plat = c.execute("SELECT * FROM publishing_platforms WHERE platform=%s", (acc["platform"],)).fetchone()
        label = "%s / %s" % (acc["platform"], acc["label"])
        if not enabled:
            problems.append({"account_id": acc["id"], "code": "publishing_disabled", "message": "publishing is switched off by an administrator"})
            continue
        if plat["mode"] == "off":
            problems.append({"account_id": acc["id"], "code": "platform_off", "message": "%s publishing is switched off by an administrator" % acc["platform"]})
            continue
        if not acc["enabled"]:
            problems.append({"account_id": acc["id"], "code": "account_disabled", "message": "%s is disabled" % label})
            continue
        if plat["mode"] == "live" and acc["credential_status"] in ("reauth_required", "revoked"):
            problems.append({"account_id": acc["id"], "code": "reauth_required", "message": "%s needs to be reconnected by an administrator" % label})
            continue
        cfg = publisher.merged_cfg(acc["platform"], plat["config"], acc["config"])
        ad = adapter(acc["platform"])
        overrides = {k: v for k, v in (("title", t.title), ("description", t.description), ("privacy", t.privacy)) if v is not None}
        if t.privacy and acc["platform"] != "youtube":
            problems.append({"account_id": acc["id"], "code": "privacy_unsupported", "message": "privacy can only be chosen for YouTube"})
            continue
        exv = dict(ex)
        if overrides.get("title"):
            exv["title"] = overrides["title"]
        issues = ad.preflight(exv, cfg)
        errs = [i for i in issues if i.level == "error"]
        if errs:
            problems.append({"account_id": acc["id"], "code": errs[0].code, "message": "%s: %s" % (label, "; ".join(i.message for i in errs))})
            continue
        plans.append({"account": acc, "platform": plat, "mode": "live" if plat["mode"] == "live" else "dry_run", "metadata": ad.build_metadata(ex, cfg, overrides),
                      "warnings": [i.message for i in issues if i.level == "warn"]})
    return plans, problems


def _ready_approved(c, eid):
    ex = c.execute("SELECT * FROM exports WHERE id=%s", (eid,)).fetchone()
    if not ex:
        raise HTTPException(404, "export not found")
    if ex["state"] != "ready" or not ex["output_path"] or not os.path.exists(ex["output_path"]):
        raise HTTPException(409, "export is not ready")
    if ex["review_state"] != "approved":
        raise HTTPException(409, {"code": "not_approved", "message": "only approved exports can be published (status: %s)" % ex["review_state"]})
    return ex


@router.post("/exports/{eid}/publish/preview")
def publish_preview(eid: int, body: PublishIn, user=Depends(require_publisher)):
    with db.conn() as c:
        ex = _ready_approved(c, eid)
        plans, problems = _plan(c, ex, body)
    return {"ok": not problems, "problems": problems,
            "targets": [{"account_id": p["account"]["id"], "platform": p["account"]["platform"], "label": p["account"]["label"], "mode": p["mode"],
                         "metadata": p["metadata"], "warnings": p["warnings"]} for p in plans]}


@router.post("/exports/{eid}/publish", status_code=201)
def publish(eid: int, body: PublishIn, request: Request, user=Depends(require_publisher), _lic=Depends(L.require_licensed)):
    s = get_settings()
    when = check_schedule(body.scheduled_at) if body.scheduled_at else None
    with db.conn() as c:
        c.execute("SELECT pg_advisory_xact_lock(%s)", (700000 + eid,))
        ex = _ready_approved(c, eid)
        plans, problems = _plan(c, ex, body)
        if problems:
            raise HTTPException(422, {"code": "publish_blocked", "message": "; ".join(p["message"] for p in problems), "problems": problems})
        created = []
        for p in plans:
            acc = p["account"]
            row = c.execute(
                "INSERT INTO publications(export_id, account_id, platform, mode, metadata, requested_by, warnings, scheduled_at, scheduled_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (export_id, account_id) WHERE state IN ('queued','running','waiting','published','needs_attention') DO NOTHING RETURNING id",
                (eid, acc["id"], acc["platform"], p["mode"], json.dumps(p["metadata"]), user["id"], json.dumps(p["warnings"]), when, user["id"] if when else None)).fetchone()
            if not row:
                existing = c.execute(PUB_SELECT + "WHERE p.export_id=%s AND p.account_id=%s AND p.state IN ('queued','running','waiting','published','needs_attention')", (eid, acc["id"])).fetchone()
                audit.log(c, "publication.deduplicated", user=user, target_type="publication", target_id=existing["id"], ip=security.client_ip(request))
                out = _pub_out(existing)
                out["deduplicated"] = True
                created.append(out)
                continue
            jid, _ = jobs.enqueue(c, "publish", {"publication_id": row["id"]}, priority=20, dedupe_key="publish:%d" % row["id"], created_by=user["id"], max_attempts=s.publish_max_attempts, run_after=when)
            c.execute("UPDATE publications SET job_id=%s WHERE id=%s", (jid, row["id"]))
            audit.log(c, "publication.requested", user=user, target_type="publication", target_id=row["id"], ip=security.client_ip(request),
                      detail={"export": eid, "platform": acc["platform"], "account": acc["label"], "mode": p["mode"], "scheduled_at": when.isoformat() if when else None, "title": p["metadata"].get("title") or p["metadata"].get("text") or p["metadata"].get("caption", "")[:80]})
            created.append(_pub_out(c.execute(PUB_SELECT + "WHERE p.id=%s", (row["id"],)).fetchone()))
    return {"items": created}


@router.get("/exports/{eid}/publications")
def export_publications(eid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        rows = c.execute(PUB_SELECT + "WHERE p.export_id=%s ORDER BY p.id DESC", (eid,)).fetchall()
    return {"items": [_pub_out(r) for r in rows]}


@router.get("/publications")
def list_publications(state: Optional[str] = None, platform: Optional[str] = None, limit: int = Query(100, ge=1, le=500), user=Depends(security.require_user)):
    where, args = [], []
    if state:
        where.append("p.state=%s")
        args.append(state)
    if platform:
        where.append("p.platform=%s")
        args.append(platform)
    w = ("WHERE " + " AND ".join(where) + " ") if where else ""
    with db.conn() as c:
        rows = c.execute(PUB_SELECT + w + "ORDER BY p.id DESC LIMIT %s", args + [limit]).fetchall()
    return {"items": [_pub_out(r) for r in rows]}


@router.get("/publications/{pid}")
def get_publication(pid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        r = c.execute(PUB_SELECT + "WHERE p.id=%s", (pid,)).fetchone()
    if not r:
        raise HTTPException(404, "publication not found")
    return _pub_out(r)


def _pub_lock(c, pid):
    r = c.execute("SELECT * FROM publications WHERE id=%s FOR UPDATE", (pid,)).fetchone()
    if not r:
        raise HTTPException(404, "publication not found")
    return r


@router.post("/publications/{pid}/retry")
def retry_publication(pid: int, request: Request, user=Depends(require_publisher)):
    with db.conn() as c:
        p = _pub_lock(c, pid)
        if p["state"] == "needs_attention":
            raise HTTPException(409, "this publication needs a person to check the platform first (use Resolve)")
        if p["state"] == "waiting":
            c.execute("UPDATE jobs SET run_after=now() WHERE id=%s AND state='queued'", (p["job_id"],))
            audit.log(c, "publication.retry_now", user=user, target_type="publication", target_id=pid, ip=security.client_ip(request))
            return {"result": "retrying now"}
        if p["state"] not in ("failed", "cancelled"):
            raise HTTPException(409, "only failed or cancelled publications can be retried (state: %s)" % p["state"])
        acc = c.execute("SELECT * FROM platform_accounts WHERE id=%s AND deleted_at IS NULL", (p["account_id"],)).fetchone()
        if not acc or not acc["enabled"]:
            raise HTTPException(409, "the account is disabled or removed")
        if p["mode"] == "live" and acc["credential_status"] in ("reauth_required", "revoked"):
            raise HTTPException(409, "reconnect the account first (Admin → Publishing)")
        if not jobs.retry(c, p["job_id"]):
            raise HTTPException(409, "job cannot be retried")
        c.execute("UPDATE publications SET state='queued', last_error=NULL, error_class=NULL, finished_at=NULL, scheduled_at=NULL WHERE id=%s", (pid,))
        audit.log(c, "publication.retry", user=user, target_type="publication", target_id=pid, ip=security.client_ip(request), detail={"resumes_from": sorted((p["state_data"] or {}).keys())})
    return {"result": "queued"}


@router.post("/publications/{pid}/cancel")
def cancel_publication(pid: int, request: Request, user=Depends(require_publisher)):
    with db.conn() as c:
        p = _pub_lock(c, pid)
        if p["state"] not in ("queued", "waiting", "running"):
            raise HTTPException(409, "cannot cancel a publication in state %s" % p["state"])
        res = jobs.cancel(c, p["job_id"])
        if res == "cancelled":
            c.execute("UPDATE publications SET state='cancelled', finished_at=now(), last_error='cancelled by user' WHERE id=%s", (pid,))
        audit.log(c, "publication.cancel", user=user, target_type="publication", target_id=pid, ip=security.client_ip(request), detail={"result": res})
    return {"result": res}


@router.post("/exports/{eid}/publications/abort-scheduled")
def abort_scheduled(eid: int, request: Request, user=Depends(require_publisher)):
    """Abort every post of this export that is still waiting for its scheduled time (nothing has started yet)."""
    n = 0
    with db.conn() as c:
        rows = c.execute("SELECT id, job_id FROM publications WHERE export_id=%s AND state='queued' AND scheduled_at IS NOT NULL ORDER BY id FOR UPDATE", (eid,)).fetchall()
        for p in rows:
            j = c.execute("SELECT state FROM jobs WHERE id=%s FOR UPDATE", (p["job_id"],)).fetchone()
            if not j or j["state"] != "queued":
                continue                                   # it has just started: leave it to the normal Cancel
            if jobs.cancel(c, p["job_id"]) == "cancelled":
                c.execute("UPDATE publications SET state='cancelled', finished_at=now(), last_error='scheduled post aborted by user' WHERE id=%s", (p["id"],))
                audit.log(c, "publication.abort_scheduled", user=user, target_type="publication", target_id=p["id"], ip=security.client_ip(request), detail={"export_id": eid})
                n += 1
    return {"aborted": n}


class RescheduleIn(BaseModel):
    scheduled_at: datetime

    @field_validator("scheduled_at")
    @classmethod
    def _tz(cls, v):
        if v.tzinfo is None:
            raise ValueError("the scheduled time must include its time zone")
        return v


def _scheduled_job(c, p):
    """The job of a post that is still waiting for its time (locked), or an HTTP error."""
    if p["state"] != "queued" or not p["scheduled_at"]:
        raise HTTPException(409, "only a scheduled post that has not started yet can be changed (state: %s)" % p["state"])
    j = c.execute("SELECT state FROM jobs WHERE id=%s FOR UPDATE", (p["job_id"],)).fetchone()
    if not j or j["state"] != "queued":
        raise HTTPException(409, "this post is already being posted")


@router.post("/publications/{pid}/reschedule")
def reschedule_publication(pid: int, body: RescheduleIn, request: Request, user=Depends(require_publisher), _lic=Depends(L.require_licensed)):
    when = check_schedule(body.scheduled_at)
    with db.conn() as c:
        p = _pub_lock(c, pid)
        _scheduled_job(c, p)
        c.execute("UPDATE jobs SET run_after=%s WHERE id=%s", (when, p["job_id"]))
        c.execute("UPDATE publications SET scheduled_at=%s, scheduled_by=%s WHERE id=%s", (when, user["id"], pid))
        audit.log(c, "publication.rescheduled", user=user, target_type="publication", target_id=pid, ip=security.client_ip(request),
                  detail={"was": p["scheduled_at"].isoformat(), "now": when.isoformat()})
        return _pub_out(c.execute(PUB_SELECT + "WHERE p.id=%s", (pid,)).fetchone())


@router.post("/publications/{pid}/publish-now")
def publish_scheduled_now(pid: int, request: Request, user=Depends(require_publisher), _lic=Depends(L.require_licensed)):
    with db.conn() as c:
        p = _pub_lock(c, pid)
        _scheduled_job(c, p)
        c.execute("UPDATE jobs SET run_after=now() WHERE id=%s", (p["job_id"],))
        c.execute("UPDATE publications SET scheduled_at=NULL WHERE id=%s", (pid,))
        audit.log(c, "publication.publish_now", user=user, target_type="publication", target_id=pid, ip=security.client_ip(request),
                  detail={"was_scheduled_for": p["scheduled_at"].isoformat()})
        return _pub_out(c.execute(PUB_SELECT + "WHERE p.id=%s", (pid,)).fetchone())


@router.post("/publications/{pid}/metrics/refresh")
def refresh_metrics(pid: int, request: Request, user=Depends(require_publisher)):
    """Ask for a new reading of the numbers; the worker picks it up within a couple of minutes."""
    s = get_settings()
    with db.conn() as c:
        p = _pub_lock(c, pid)
        if p["state"] != "published" or p["mode"] != "live" or not p["external_id"]:
            raise HTTPException(409, "numbers exist only for posts that were really published")
        if p["metrics_checked_at"] and (datetime.now(timezone.utc) - p["metrics_checked_at"]).total_seconds() < s.metrics_min_refresh_s:
            raise HTTPException(409, "the numbers were read less than %d minutes ago" % max(1, s.metrics_min_refresh_s // 60))
        c.execute("UPDATE publications SET metrics_next_at=now() WHERE id=%s", (pid,))
        audit.log(c, "publication.metrics_refresh", user=user, target_type="publication", target_id=pid, ip=security.client_ip(request))
    return {"result": "queued", "note": "the worker reads it within about %d minutes" % max(1, s.metrics_poll_s // 60 + 1)}


class ResolveIn(BaseModel):
    action: str = Field(pattern="^(mark_published|retry_anyway|discard)$")
    external_url: Optional[str] = Field(default=None, max_length=500)
    external_id: Optional[str] = Field(default=None, max_length=200)
    confirm: bool = False
    note: Optional[str] = Field(default=None, max_length=500)


@router.post("/publications/{pid}/resolve")
def resolve_publication(pid: int, body: ResolveIn, request: Request, user=Depends(security.require_admin)):
    """A person has looked at the platform. This is the ONLY way out of needs_attention, and the way to re-post something
    that was deleted on the platform after being published."""
    with db.conn() as c:
        p = _pub_lock(c, pid)
        if p["state"] not in ("needs_attention", "published"):
            raise HTTPException(409, "nothing to resolve (state: %s)" % p["state"])
        if body.action == "mark_published":
            if p["state"] != "needs_attention":
                raise HTTPException(409, "already published")
            if not body.external_url:
                raise HTTPException(422, "enter the URL of the post you found on the platform")
            c.execute("UPDATE publications SET state='published', external_url=%s, external_id=COALESCE(%s, external_id), finished_at=now(), last_error=%s, "
                      "metrics_next_at=CASE WHEN COALESCE(%s, external_id) IS NOT NULL AND mode='live' THEN now() END WHERE id=%s",
                      (body.external_url, body.external_id, "resolved by %s: %s" % (user["username"], body.note or "confirmed on platform"), body.external_id, pid))
        elif body.action == "retry_anyway":
            if p["state"] != "needs_attention" or not body.confirm:
                raise HTTPException(422, "set confirm=true: retrying may create a duplicate post if the first attempt actually succeeded")
            sd = dict(p["state_data"] or {})
            sd.pop("intent", None)
            c.execute("UPDATE publications SET state='queued', state_data=%s, last_error=NULL, error_class=NULL, finished_at=NULL WHERE id=%s", (json.dumps(sd), pid))
            if not jobs.retry(c, p["job_id"]):
                c.execute("UPDATE jobs SET state='queued', attempts=0, error=NULL, run_after=now(), locked_by=NULL WHERE id=%s", (p["job_id"],))
        else:   # discard
            c.execute("UPDATE publications SET state='cancelled', finished_at=now(), last_error=%s WHERE id=%s",
                      ("discarded by %s: %s" % (user["username"], body.note or "post removed / not wanted"), pid))
        audit.log(c, "publication.resolved", user=user, target_type="publication", target_id=pid, ip=security.client_ip(request),
                  detail={"action": body.action, "url": body.external_url, "note": body.note})
        return _pub_out(c.execute(PUB_SELECT + "WHERE p.id=%s", (pid,)).fetchone())


# ============================================================================================== administration
class GlobalIn(BaseModel):
    enabled: bool


class PlatformIn(BaseModel):
    mode: str = Field(pattern="^(off|dry_run|live)$")
    config: dict = Field(default_factory=dict)


class AccountPatch(BaseModel):
    label: Optional[str] = Field(default=None, max_length=100)
    enabled: Optional[bool] = None
    config: Optional[dict] = None


class ManualAccount(BaseModel):
    platform: str = Field(pattern="^(youtube|facebook|instagram|x)$")
    label: str = Field(min_length=1, max_length=100)
    external_id: str = Field(min_length=1, max_length=100)
    external_name: Optional[str] = Field(default=None, max_length=200)
    access_token: str = Field(min_length=4, max_length=4000)
    refresh_token: Optional[str] = Field(default=None, max_length=4000)
    expires_at: Optional[str] = None
    config: dict = Field(default_factory=dict)


def _acc_out(a):
    a = {k: v for k, v in dict(a).items() if k != "credentials_enc"}
    a["has_credentials"] = True
    return a


@admin_router.get("/state")
def admin_state(user=Depends(security.require_admin)):
    s = get_settings()
    with db.conn() as c:
        enabled = _global_enabled(c)
        plats = c.execute("SELECT * FROM publishing_platforms ORDER BY platform").fetchall()
        accs = c.execute("SELECT id, platform, label, external_id, external_name, enabled, token_expires_at, credential_status, status_detail, last_checked_at, last_ok_at, config, created_at "
                         "FROM platform_accounts WHERE deleted_at IS NULL ORDER BY platform, label").fetchall()
        counts = c.execute("SELECT state, count(*) AS n FROM publications WHERE state IN ('needs_attention','waiting','failed','queued','running') GROUP BY state").fetchall()
    key_ok = True
    try:
        crypto._fernet()
    except crypto.CryptoError:
        key_ok = False
    return {"enabled": enabled, "encryption_key_configured": key_ok, "public_base_url": s.public_base_url,
            "oauth_clients": {"youtube": bool(s.google_client_id), "x": bool(s.x_client_id), "meta": bool(s.meta_app_id)},
            "redirect_uris": {f: oauth.redirect_uri(f) for f in ("youtube", "x", "meta")},
            "platforms": [{"platform": p["platform"], "mode": p["mode"], "config": p["config"], "defaults": rules.DEFAULTS[p["platform"]], "updated_at": p["updated_at"]} for p in plats],
            "accounts": [_acc_out(a) for a in accs], "publications": {r["state"]: r["n"] for r in counts}}


@admin_router.put("/global")
def set_global(body: GlobalIn, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        c.execute("INSERT INTO system_state(key, value) VALUES ('publishing', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                  (json.dumps({"enabled": body.enabled}),))
        audit.log(c, "publishing.global_switch", user=user, ip=security.client_ip(request), detail={"enabled": body.enabled})
    return {"enabled": body.enabled}


@admin_router.put("/platforms/{platform}")
def set_platform(platform: str, body: PlatformIn, request: Request, user=Depends(security.require_admin)):
    if platform not in PLATFORMS:
        raise HTTPException(404, "unknown platform")
    cfg = _known_cfg(platform, body.config, "admin")
    with db.conn() as c:
        if body.mode == "live":
            n = c.execute("SELECT count(*) AS n FROM platform_accounts WHERE platform=%s AND enabled AND deleted_at IS NULL AND credential_status IN ('ok','expiring')", (platform,)).fetchone()["n"]
            if not n:
                raise HTTPException(409, "connect at least one healthy account before switching %s to live (use dry_run to rehearse)" % platform)
        old = c.execute("SELECT mode FROM publishing_platforms WHERE platform=%s FOR UPDATE", (platform,)).fetchone()
        c.execute("UPDATE publishing_platforms SET mode=%s, config=%s, updated_by=%s, updated_at=now() WHERE platform=%s", (body.mode, json.dumps(cfg), user["id"], platform))
        audit.log(c, "publishing.platform_updated", user=user, target_type="platform", target_id=platform, ip=security.client_ip(request),
                  detail={"mode": body.mode, "was": old["mode"], "config": cfg})
    return {"platform": platform, "mode": body.mode, "config": cfg}


@admin_router.post("/accounts/manual", status_code=201)
def manual_account(body: ManualAccount, request: Request, user=Depends(security.require_admin)):
    cfg = _known_cfg(body.platform, body.config, "admin")
    creds = {"access_token": body.access_token, "refresh_token": body.refresh_token, "expires_at": body.expires_at, "manual": True}
    try:
        enc = crypto.encrypt_json(creds)
    except crypto.CryptoError as e:
        raise HTTPException(409, str(e))
    with db.conn() as c:
        if c.execute("SELECT 1 FROM platform_accounts WHERE platform=%s AND external_id=%s AND deleted_at IS NULL", (body.platform, body.external_id)).fetchone():
            raise HTTPException(409, "this account is already connected")
        a = c.execute("INSERT INTO platform_accounts(platform, label, external_id, external_name, credentials_enc, token_expires_at, config, created_by, credential_status) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (body.platform, body.label, body.external_id, body.external_name, enc,
                                                                            oauth.parse_ts(body.expires_at), json.dumps(cfg), user["id"], oauth.expiry_status(creds))).fetchone()
        audit.log(c, "publishing.account_added", user=user, target_type="account", target_id=a["id"], ip=security.client_ip(request), detail={"platform": body.platform, "label": body.label, "method": "manual"})
    return {"id": a["id"]}


@admin_router.patch("/accounts/{aid}")
def patch_account(aid: int, body: AccountPatch, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        a = c.execute("SELECT * FROM platform_accounts WHERE id=%s AND deleted_at IS NULL FOR UPDATE", (aid,)).fetchone()
        if not a:
            raise HTTPException(404, "account not found")
        detail = {}
        if body.label is not None:
            c.execute("UPDATE platform_accounts SET label=%s WHERE id=%s", (body.label, aid))
            detail["label"] = body.label
        if body.enabled is not None:
            c.execute("UPDATE platform_accounts SET enabled=%s WHERE id=%s", (body.enabled, aid))
            detail["enabled"] = body.enabled
        if body.config is not None:
            cfg = _known_cfg(a["platform"], body.config, "admin")
            c.execute("UPDATE platform_accounts SET config=%s WHERE id=%s", (json.dumps(cfg), aid))
            detail["config"] = cfg
        audit.log(c, "publishing.account_updated", user=user, target_type="account", target_id=aid, ip=security.client_ip(request), detail=detail)
    return {"ok": True}


class Creds(BaseModel):
    access_token: str = Field(min_length=4, max_length=4000)
    refresh_token: Optional[str] = Field(default=None, max_length=4000)
    expires_at: Optional[str] = None


@admin_router.put("/accounts/{aid}/credentials")
def replace_credentials(aid: int, body: Creds, request: Request, user=Depends(security.require_admin)):
    """Reconnect an account by pasting new tokens (alternative to the OAuth flow). Marks the account healthy again."""
    creds = {"access_token": body.access_token, "refresh_token": body.refresh_token, "expires_at": body.expires_at, "manual": True}
    with db.conn() as c:
        a = c.execute("SELECT id FROM platform_accounts WHERE id=%s AND deleted_at IS NULL FOR UPDATE", (aid,)).fetchone()
        if not a:
            raise HTTPException(404, "account not found")
        try:
            oauth.store(c, aid, creds, status=oauth.expiry_status(creds), detail="credentials replaced by %s" % user["username"])
        except crypto.CryptoError as e:
            raise HTTPException(409, str(e))
        audit.log(c, "publishing.credentials_replaced", user=user, target_type="account", target_id=aid, ip=security.client_ip(request))
    return {"ok": True}


@admin_router.delete("/accounts/{aid}")
def delete_account(aid: int, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        busy = c.execute("SELECT count(*) AS n FROM publications WHERE account_id=%s AND state IN ('queued','running','waiting','needs_attention')", (aid,)).fetchone()["n"]
        if busy:
            raise HTTPException(409, "%d publication(s) are still in progress for this account" % busy)
        r = c.execute("UPDATE platform_accounts SET deleted_at=now(), enabled=false, credentials_enc=NULL, credential_status='revoked' WHERE id=%s AND deleted_at IS NULL RETURNING id", (aid,)).fetchone()
        if not r:
            raise HTTPException(404, "account not found")
        audit.log(c, "publishing.account_removed", user=user, target_type="account", target_id=aid, ip=security.client_ip(request),
                  detail={"note": "stored credentials erased; revoke the app's access in the platform's own security settings too"})
    return {"ok": True}


@admin_router.post("/accounts/{aid}/test")
def test_account(aid: int, request: Request, user=Depends(security.require_admin)):
    """Cheap authenticated read (channels.list / page / me): proves the token works and names the account."""
    with db.conn() as c:
        a = c.execute("SELECT * FROM platform_accounts WHERE id=%s AND deleted_at IS NULL", (aid,)).fetchone()
        if not a:
            raise HTTPException(404, "account not found")
        plat = c.execute("SELECT * FROM publishing_platforms WHERE platform=%s", (a["platform"],)).fetchone()
    http = publisher.HTTP_FACTORY()
    try:
        cfg = publisher.merged_cfg(a["platform"], plat["config"], a["config"])
        ctx = Ctx({"state_data": {}, "metadata": {}, "started_at": None}, a, {}, http, oauth.TokenProvider(a, http), lambda s: None, lambda: False, lambda f: None, None, None, cfg)
        info = adapter(a["platform"]).test_connection(ctx)
        oauth.set_status(aid, oauth.expiry_status(oauth.load(aid)), "connection test ok: %s" % info.get("name"))
        with db.conn() as c:
            c.execute("UPDATE platform_accounts SET external_name=COALESCE(%s, external_name) WHERE id=%s", (info.get("name"), aid))
            audit.log(c, "publishing.account_tested", user=user, target_type="account", target_id=aid, ip=security.client_ip(request), detail={"ok": True})
        return {"ok": True, **info}
    except (PublishError, crypto.CryptoError) as e:
        status = "reauth_required" if getattr(e, "error_class", "") == "token_expired" else None
        if status:
            oauth.set_status(aid, status, str(e))
        with db.conn() as c:
            audit.log(c, "publishing.account_tested", user=user, target_type="account", target_id=aid, ip=security.client_ip(request), detail={"ok": False, "error": str(e)[:200]})
        return {"ok": False, "error_class": getattr(e, "error_class", "crypto"), "error": str(e)}
    finally:
        http.close()


# ---------------------------------------------------------------------------------------- OAuth connect flows
FAMILIES = ("youtube", "x", "meta")


@admin_router.post("/oauth/{family}/start")
def oauth_start(family: str, request: Request, user=Depends(security.require_admin)):
    if family not in FAMILIES:
        raise HTTPException(404, "unknown provider")
    try:
        crypto._fernet()
    except crypto.CryptoError as e:
        raise HTTPException(409, str(e))
    state = secrets.token_urlsafe(32)
    verifier, challenge = oauth.pkce_pair()
    try:
        url = oauth.auth_url(family, state, challenge)
    except PublishError as e:
        raise HTTPException(409, str(e))
    with db.conn() as c:
        c.execute("DELETE FROM oauth_states WHERE expires_at < now()")
        c.execute("INSERT INTO oauth_states(state, platform, user_id, code_verifier, expires_at) VALUES (%s,%s,%s,%s, now() + interval '15 minutes')", (state, family, user["id"], verifier))
        audit.log(c, "publishing.oauth_started", user=user, ip=security.client_ip(request), detail={"provider": family})
    return {"url": url, "redirect_uri": oauth.redirect_uri(family)}


def _upsert_account(c, platform, ext_id, name, creds, user_id, label=None):
    enc = crypto.encrypt_json(creds)
    exp = oauth.parse_ts(creds.get("expires_at"))
    existing = c.execute("SELECT id FROM platform_accounts WHERE platform=%s AND external_id=%s AND deleted_at IS NULL", (platform, ext_id)).fetchone()
    if existing:
        c.execute("UPDATE platform_accounts SET credentials_enc=%s, token_expires_at=%s, credential_status='ok', status_detail='reconnected', external_name=%s, enabled=true, last_ok_at=now() WHERE id=%s",
                  (enc, exp, name, existing["id"]))
        return existing["id"], False
    r = c.execute("INSERT INTO platform_accounts(platform, label, external_id, external_name, credentials_enc, token_expires_at, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                  (platform, label or name or ext_id, ext_id, name, enc, exp, user_id)).fetchone()
    return r["id"], True


@admin_router.get("/oauth/{family}/callback")
def oauth_callback(family: str, request: Request, code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    """Called by the browser after the platform's consent screen. The session cookie is SameSite=Strict and is NOT sent on this
    cross-site redirect, so authority comes from the single-use `state` created by an authenticated administrator."""
    s = get_settings()
    back = s.public_base_url.rstrip("/") + "/admin?tab=publishing&"
    if family not in FAMILIES or not state:
        return RedirectResponse(back + "oauth=error&msg=invalid+request")
    with db.conn() as c:
        st = c.execute("DELETE FROM oauth_states WHERE state=%s AND platform=%s AND expires_at > now() AND result_enc IS NULL RETURNING *", (state, family)).fetchone()
    if not st:
        return RedirectResponse(back + "oauth=error&msg=link+expired+or+already+used")
    if error or not code:
        return RedirectResponse(back + "oauth=error&msg=" + (error or "cancelled").replace(" ", "+")[:80])
    http = publisher.HTTP_FACTORY()
    try:
        creds = oauth.exchange_code(http, family, code, st["code_verifier"])
        with db.conn() as c:
            user = c.execute("SELECT * FROM users WHERE id=%s AND is_active AND 'admin' = ANY(roles)", (st["user_id"],)).fetchone()
            if not user:
                return RedirectResponse(back + "oauth=error&msg=not+an+administrator")
            if family == "meta":
                pages = oauth.meta_pages(http, creds["access_token"])
                new = secrets.token_urlsafe(32)
                c.execute("INSERT INTO oauth_states(state, platform, user_id, result_enc, expires_at) VALUES (%s,'meta',%s,%s, now() + interval '15 minutes')",
                          (new, user["id"], crypto.encrypt_json({"pages": pages})))
                return RedirectResponse(back + "oauth=select&state=" + new)
            plat = c.execute("SELECT * FROM publishing_platforms WHERE platform=%s", (family,)).fetchone()
            acc_stub = {"id": 0, "platform": family, "external_id": ""}
            ctx = Ctx({"state_data": {}, "metadata": {}, "started_at": None}, acc_stub, {}, http, type("T", (), {"access": lambda self: creds["access_token"]})(),
                      lambda x: None, lambda: False, lambda f: None, None, None, publisher.merged_cfg(family, plat["config"], {}))
            info = adapter(family).test_connection(ctx)
            aid, created = _upsert_account(c, family, info["external_id"], info["name"], creds, user["id"])
            audit.log(c, "publishing.account_added" if created else "publishing.account_reconnected", user=user, target_type="account", target_id=aid,
                      ip=security.client_ip(request), detail={"platform": family, "method": "oauth", "name": info["name"]})
        return RedirectResponse(back + "oauth=ok&account=%d" % aid)
    except PublishError as e:
        return RedirectResponse(back + "oauth=error&msg=" + str(e).replace(" ", "+")[:120])
    finally:
        http.close()


@admin_router.get("/oauth/meta/pending/{state}")
def meta_pending(state: str, user=Depends(security.require_admin)):
    with db.conn() as c:
        st = c.execute("SELECT * FROM oauth_states WHERE state=%s AND user_id=%s AND expires_at > now() AND result_enc IS NOT NULL", (state, user["id"])).fetchone()
    if not st:
        raise HTTPException(404, "selection expired; start the connection again")
    pages = crypto.decrypt_json(st["result_enc"])["pages"]
    return {"pages": [{"id": p["id"], "name": p["name"], "instagram": (p.get("instagram_business_account") or {}).get("username")} for p in pages]}


class MetaSelect(BaseModel):
    state: str
    page_id: str
    connect_instagram: bool = True


@admin_router.post("/oauth/meta/select")
def meta_select(body: MetaSelect, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        st = c.execute("SELECT * FROM oauth_states WHERE state=%s AND user_id=%s AND expires_at > now() AND result_enc IS NOT NULL FOR UPDATE", (body.state, user["id"])).fetchone()
        if not st:
            raise HTTPException(404, "selection expired; start the connection again")
        page = next((p for p in crypto.decrypt_json(st["result_enc"])["pages"] if p["id"] == body.page_id), None)
        if not page:
            raise HTTPException(404, "page not in the authorised list")
        c.execute("DELETE FROM oauth_states WHERE state=%s", (body.state,))
        creds = {"access_token": page["access_token"], "refresh_token": None, "expires_at": None}
        made = []
        aid, created = _upsert_account(c, "facebook", page["id"], page["name"], creds, user["id"])
        made.append(aid)
        ig = page.get("instagram_business_account")
        if body.connect_instagram and ig:
            aid2, _ = _upsert_account(c, "instagram", ig["id"], ig.get("username") or ig["id"], dict(creds), user["id"])
            made.append(aid2)
        audit.log(c, "publishing.account_added", user=user, target_type="account", target_id=made[0], ip=security.client_ip(request),
                  detail={"platform": "meta", "page": page["name"], "instagram": bool(ig and body.connect_instagram), "method": "oauth"})
    return {"accounts": made}
