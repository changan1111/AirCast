"""Publishing calendar, performance dashboard and publishing monitor (read-only views over publications)."""
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import db, license as L, security
from ..config import get_settings
from ..publishing import metrics_calc as mc, rules

router = APIRouter(prefix="/api")
require_publisher = security.require_roles("admin", "approver")

# A readable name for a post: what the person typed for the platform, else the clip's name.
TITLE = ("COALESCE(NULLIF(p.metadata->>'title',''), NULLIF(p.metadata->>'text',''), NULLIF(left(p.metadata->>'caption', 80),''), "
         "NULLIF(e.name,''), 'Clip #' || e.id)")


def _tz(name):
    try:
        ZoneInfo(name)
        return name
    except Exception:
        return "UTC"


# ------------------------------------------------------------------------------------------------------ calendar
@router.get("/publishing/calendar")
def calendar(start: datetime, end: datetime, platform: Optional[str] = None, user=Depends(security.require_user)):
    """Everything posted, waiting for its time, or failed (aborted and cancelled posts are not shown) between start and end (at most 62 days), placed on the day it belongs to."""
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(422, "start and end must include a time zone")
    if end <= start or end - start > timedelta(days=62):
        raise HTTPException(422, "choose a range of at most 62 days")
    q = ("SELECT * FROM (SELECT p.id, p.export_id, p.platform, p.state, p.mode, p.external_url, p.last_error, p.error_class, p.scheduled_at, "
         "a.label AS account_label, u.display_name AS requested_by_name, " + TITLE + " AS title, lm.views, "
         "(p.state='queued' AND p.scheduled_at > now()) AS scheduled, "
         "CASE WHEN p.state='published' THEN COALESCE(p.finished_at, p.created_at) ELSE COALESCE(p.scheduled_at, p.finished_at, p.created_at) END AS when_at "
         "FROM publications p JOIN exports e ON e.id=p.export_id JOIN platform_accounts a ON a.id=p.account_id LEFT JOIN users u ON u.id=p.requested_by "
         "LEFT JOIN publication_latest_metrics lm ON lm.publication_id=p.id WHERE p.state <> 'cancelled' AND (%s::text IS NULL OR p.platform=%s)) x "
         "WHERE x.when_at >= %s AND x.when_at < %s ORDER BY x.when_at LIMIT 1000")
    with db.conn() as c:
        return {"items": c.execute(q, (platform, platform, start, end)).fetchall()}


# ------------------------------------------------------------------------------------------------------ one post's numbers
@router.get("/publications/{pid}/metrics")
def publication_metrics(pid: int, user=Depends(security.require_user)):
    with db.conn() as c:
        p = c.execute("SELECT id, state, mode, metrics_status, metrics_detail, metrics_checked_at, metrics_next_at FROM publications WHERE id=%s", (pid,)).fetchone()
        if not p:
            raise HTTPException(404, "publication not found")
        rows = c.execute("SELECT fetched_at, age_hours, views, likes, comments, shares, saves, reach FROM publication_metrics "
                         "WHERE publication_id=%s ORDER BY fetched_at", (pid,)).fetchall()
    return {"status": p["metrics_status"], "detail": p["metrics_detail"], "checked_at": p["metrics_checked_at"], "next_at": p["metrics_next_at"], "points": rows}


# ------------------------------------------------------------------------------------------------------ performance dashboard
@router.get("/analytics/summary")
def summary(days: int = Query(30, ge=1, le=365), platform: Optional[str] = None, tz: str = "UTC", mine: bool = False, user=Depends(security.require_user)):
    """Numbers for posts published in the last `days` days. Admins and approvers see everybody (and the editor and approver tables);
    everyone else sees only the clips they made."""
    tz = _tz(tz)
    privileged = security.has_role(user, "admin", "approver")
    mine = mine or not privileged
    since = datetime.now(timezone.utc) - timedelta(days=days)
    where, args = ["p.state='published'", "p.mode='live'", "p.finished_at >= %s"], [since]
    if platform:
        where.append("p.platform=%s"); args.append(platform)
    if mine:
        where.append("e.created_by=%s"); args.append(user["id"])
    base = ("WITH base AS (SELECT p.id, p.platform, p.external_url, p.finished_at, p.metrics_status, p.metrics_detail, e.created_by AS editor_id, " + TITLE + " AS title, "
            "lm.views, lm.likes, lm.comments, lm.shares, lm.saves, lm.reach FROM publications p JOIN exports e ON e.id=p.export_id "
            "LEFT JOIN publication_latest_metrics lm ON lm.publication_id=p.id WHERE " + " AND ".join(where) + ") ")
    eng = "(COALESCE(likes,0)+COALESCE(comments,0)+COALESCE(shares,0)+COALESCE(saves,0))"
    with db.conn() as c:
        t = c.execute(base + "SELECT count(*) AS published, count(views) AS with_views, COALESCE(sum(views),0)::bigint AS views, COALESCE(sum(likes),0)::bigint AS likes, "
                      "COALESCE(sum(comments),0)::bigint AS comments, COALESCE(sum(shares),0)::bigint AS shares, COALESCE(sum(saves),0)::bigint AS saves, "
                      "COALESCE(sum(" + eng + "),0)::bigint AS engagement FROM base", args).fetchone()
        by_platform = c.execute(base + "SELECT platform, count(*) AS published, COALESCE(sum(views),0)::bigint AS views, COALESCE(sum(" + eng + "),0)::bigint AS engagement, "
                                "COALESCE(round(avg(views)),0)::bigint AS avg_views FROM base GROUP BY platform ORDER BY views DESC", args).fetchall()
        by_day = c.execute(base + "SELECT to_char((finished_at AT TIME ZONE %s)::date, 'YYYY-MM-DD') AS day, count(*) AS published, COALESCE(sum(views),0)::bigint AS views "
                           "FROM base GROUP BY 1 ORDER BY 1", args + [tz]).fetchall()
        by_hour = c.execute(base + "SELECT EXTRACT(hour FROM finished_at AT TIME ZONE %s)::int AS hour, count(*) AS published, "
                            "COALESCE(round(avg(views)),0)::bigint AS avg_views FROM base WHERE views IS NOT NULL GROUP BY 1 ORDER BY 1", args + [tz]).fetchall()
        top = c.execute(base + "SELECT b.id AS publication_id, b.title, b.platform, b.external_url, b.finished_at, b.views, b.likes, b.comments, b.shares, "
                        "u.display_name AS editor FROM base b LEFT JOIN users u ON u.id=b.editor_id WHERE b.views IS NOT NULL "
                        "ORDER BY b.views DESC LIMIT 10", args).fetchall()
        waiting = c.execute(base + "SELECT count(*) AS n, count(*) FILTER (WHERE metrics_status IN ('unavailable','partial','not_found')) AS problems FROM base WHERE views IS NULL", args).fetchone()
        last = c.execute("SELECT max(metrics_checked_at) AS last FROM publications").fetchone()
        editors, approvers = [], []
        if privileged and not mine:
            made = {r["id"]: r for r in c.execute(
                "SELECT u.id, u.display_name AS name, count(*) FILTER (WHERE e.state IN ('ready','expired')) AS clips_made, "
                "count(*) FILTER (WHERE e.review_state='approved') AS approved, count(*) FILTER (WHERE e.review_state='rejected') AS rejected "
                "FROM exports e JOIN users u ON u.id=e.created_by WHERE e.created_at >= %s GROUP BY u.id, u.display_name", (since,)).fetchall()}
            posted = {r["editor_id"]: r for r in c.execute(
                base + "SELECT editor_id, count(*) AS published, COALESCE(sum(views),0)::bigint AS views, COALESCE(sum(" + eng + "),0)::bigint AS engagement, "
                "COALESCE(round(avg(views)),0)::bigint AS avg_views FROM base GROUP BY editor_id", args).fetchall()}
            for uid in set(made) | set(posted):
                m, pst = made.get(uid), posted.get(uid)
                name = m["name"] if m else c.execute("SELECT display_name FROM users WHERE id=%s", (uid,)).fetchone()["display_name"]
                editors.append({"user_id": uid, "name": name, "clips_made": (m or {}).get("clips_made", 0), "approved": (m or {}).get("approved", 0),
                                "rejected": (m or {}).get("rejected", 0), "published": (pst or {}).get("published", 0), "views": (pst or {}).get("views", 0),
                                "engagement": (pst or {}).get("engagement", 0), "avg_views": (pst or {}).get("avg_views", 0)})
            editors.sort(key=lambda r: (-r["views"], -r["published"], -r["clips_made"]))
            approvers = c.execute(
                "SELECT u.id AS user_id, u.display_name AS name, count(*) AS reviewed, count(*) FILTER (WHERE e.review_state='approved') AS approved, "
                "count(*) FILTER (WHERE e.review_state='rejected') AS rejected, "
                "round((avg(extract(epoch FROM (e.reviewed_at - e.submitted_at))) / 60)::numeric)::int AS avg_minutes FROM exports e "
                "JOIN users u ON u.id=e.reviewed_by WHERE e.reviewed_at >= %s AND e.review_state IN ('approved','rejected') "
                "GROUP BY u.id, u.display_name ORDER BY reviewed DESC", (since,)).fetchall()
    t["engagement_rate"] = mc.engagement_rate({"views": t["views"], "likes": t["likes"], "comments": t["comments"], "shares": t["shares"], "saves": t["saves"]})
    t["avg_views"] = int(round(t["views"] / t["with_views"])) if t["with_views"] else 0
    for r in top:
        r["engagement_rate"] = mc.engagement_rate(r)
    return {"days": days, "scope": "mine" if mine else "all", "tz": tz, "totals": t, "by_platform": by_platform, "by_day": by_day, "by_hour": by_hour,
            "top": top, "awaiting_numbers": waiting["n"], "number_problems": waiting["problems"], "last_checked": last["last"],
            "editors": editors, "approvers": approvers}


# ------------------------------------------------------------------------------------------------------ publishing monitor
def _quota_limit(platform, plat_cfg):
    cfg = rules.effective(platform, plat_cfg, {})
    return cfg.get("daily_upload_limit") or cfg.get("daily_api_posts")


def build_monitor(c):
    s = get_settings()
    now = datetime.now(timezone.utc)
    alerts = []

    def alert(level, code, message, **extra):
        alerts.append({"level": level, "code": code, "message": message, **extra})

    glob = c.execute("SELECT value FROM system_state WHERE key='publishing'").fetchone()
    enabled = bool(glob and glob["value"].get("enabled"))
    plats = c.execute("SELECT platform, mode, config FROM publishing_platforms ORDER BY platform").fetchall()
    worker = c.execute("SELECT count(*) AS n, max(heartbeat_at) AS last FROM workers WHERE kind='worker' AND heartbeat_at > now() - interval '90 seconds'").fetchone()
    counts = c.execute(
        "SELECT count(*) FILTER (WHERE state='queued' AND scheduled_at > now()) AS scheduled, "
        "count(*) FILTER (WHERE state='queued' AND (scheduled_at IS NULL OR scheduled_at <= now())) AS queued, "
        "count(*) FILTER (WHERE state='running') AS running, count(*) FILTER (WHERE state='waiting') AS waiting, "
        "count(*) FILTER (WHERE state='needs_attention') AS needs_attention, "
        "count(*) FILTER (WHERE state='failed' AND finished_at > now() - interval '24 hours') AS failed_24h, "
        "count(*) FILTER (WHERE state='published' AND mode='live' AND finished_at > now() - interval '24 hours') AS published_24h, "
        "count(*) FILTER (WHERE state='queued' AND scheduled_at < now() - interval '5 minutes') AS overdue FROM publications").fetchone()
    next_up = c.execute("SELECT p.id, p.platform, p.scheduled_at AS when_at, a.label AS account_label, " + TITLE + " AS title FROM publications p "
                        "JOIN exports e ON e.id=p.export_id JOIN platform_accounts a ON a.id=p.account_id "
                        "WHERE p.state='queued' AND p.scheduled_at > now() ORDER BY p.scheduled_at LIMIT 5").fetchall()
    stats = {r["account_id"]: r for r in c.execute(
        "SELECT account_id, count(*) FILTER (WHERE state='published' AND mode='live') AS published, count(*) FILTER (WHERE state='failed') AS failed "
        "FROM publications WHERE created_at > now() - interval '30 days' GROUP BY account_id").fetchall()}
    accounts = c.execute("SELECT id, platform, label, external_name, enabled, credential_status, status_detail, token_expires_at, last_checked_at, last_ok_at "
                         "FROM platform_accounts WHERE deleted_at IS NULL ORDER BY platform, label").fetchall()
    for a in accounts:
        st = stats.get(a["id"]) or {}
        a["published_30d"], a["failed_30d"] = st.get("published", 0), st.get("failed", 0)
        a["health"] = "bad" if a["credential_status"] in ("reauth_required", "revoked") else "warn" if a["credential_status"] == "expiring" else "ok"
        if not a["enabled"]:
            a["health"] = "off"
        if a["enabled"] and a["health"] == "bad":
            alert("bad", "account_reconnect", "%s account \"%s\" must be reconnected: %s" % (a["platform"], a["label"], a["status_detail"] or a["credential_status"]), account_id=a["id"])
        elif a["enabled"] and a["health"] == "warn":
            alert("warn", "account_expiring", "%s account \"%s\" access is about to expire: reconnect it soon." % (a["platform"], a["label"]), account_id=a["id"])
    success = c.execute("SELECT platform, count(*) FILTER (WHERE state='published' AND mode='live') AS published, count(*) FILTER (WHERE state='failed') AS failed "
                        "FROM publications WHERE COALESCE(finished_at, created_at) > now() - interval '7 days' GROUP BY platform ORDER BY platform").fetchall()
    for r in success:
        tot = r["published"] + r["failed"]
        r["rate"] = round(r["published"] * 100.0 / tot, 1) if tot else None
    errors = c.execute("SELECT COALESCE(error_class,'unknown') AS error_class, count(*) AS n FROM publications WHERE state IN ('failed','needs_attention') "
                       "AND COALESCE(finished_at, created_at) > now() - interval '7 days' GROUP BY 1 ORDER BY n DESC").fetchall()
    quota = []
    for pl in plats:
        lim = _quota_limit(pl["platform"], pl["config"])
        if not lim:
            continue
        used = c.execute("SELECT count(*) AS n FROM publications WHERE platform=%s AND mode='live' AND state IN ('published','running') "
                         "AND COALESCE(finished_at, started_at, created_at) > now() - interval '24 hours'", (pl["platform"],)).fetchone()["n"]
        quota.append({"platform": pl["platform"], "used": used, "limit": lim, "pct": round(used * 100.0 / lim)})
        if used >= 0.8 * lim:
            alert("warn", "quota", "%s: %d of %d posts allowed per 24 hours are used." % (pl["platform"], used, lim), platform=pl["platform"])
    attention = c.execute(
        "SELECT p.id, p.export_id, p.platform, p.state, p.error_class, p.last_error, p.scheduled_at, COALESCE(p.finished_at, p.created_at) AS when_at, a.label AS account_label, "
        + TITLE + " AS title FROM publications p JOIN exports e ON e.id=p.export_id JOIN platform_accounts a ON a.id=p.account_id "
        "WHERE p.state IN ('needs_attention','waiting') OR (p.state='failed' AND p.finished_at > now() - interval '3 days') "
        "OR (p.state='running' AND p.started_at < now() - interval '2 hours') OR (p.state='queued' AND p.scheduled_at < now() - interval '5 minutes') "
        "ORDER BY when_at DESC LIMIT 25").fetchall()
    m = c.execute("SELECT count(*) FILTER (WHERE metrics_next_at IS NOT NULL) AS pending, "
                  "count(*) FILTER (WHERE state='published' AND mode='live' AND metrics_status IN ('unavailable','partial','not_found','no_id')) AS problems, "
                  "max(metrics_checked_at) AS last FROM publications").fetchone()
    lic = L.current(c)

    busy = counts["scheduled"] + counts["queued"] + counts["running"]
    if lic["blocking"]:
        alert("bad", "licence", "The licence has lapsed: publishing is paused. " + (lic.get("message") or ""))
    if busy and not worker["n"]:
        alert("bad", "worker_down", "The background worker is not running, so %d waiting post(s) will not go out. Start AirCast's worker." % busy)
    if counts["needs_attention"]:
        alert("bad", "needs_attention", "%d post(s) need a person to check whether they were published (see the list below)." % counts["needs_attention"])
    if counts["overdue"] and worker["n"]:
        alert("bad", "overdue", "%d scheduled post(s) are more than 5 minutes late." % counts["overdue"])
    if counts["scheduled"] and not enabled:
        alert("warn", "switched_off", "%d post(s) are scheduled but publishing is switched off: they will be reported as missed." % counts["scheduled"])
    for pl in plats:
        if pl["mode"] == "off" and counts["scheduled"]:
            alert("info", "platform_off", "%s is switched off." % pl["platform"], platform=pl["platform"])
    if counts["failed_24h"]:
        alert("warn", "failed", "%d post(s) failed in the last 24 hours." % counts["failed_24h"])
    if counts["waiting"]:
        alert("warn", "waiting", "%d post(s) are paused (platform limit or switch) and will continue by themselves." % counts["waiting"])
    if m["problems"]:
        alert("info", "metrics_problems", "The numbers of %d post(s) cannot be read (permission missing, post deleted or account disconnected)." % m["problems"])
    order = {"bad": 0, "warn": 1, "info": 2}
    alerts.sort(key=lambda a: order[a["level"]])
    return {"generated_at": now, "publishing_enabled": enabled, "platforms": [{"platform": p["platform"], "mode": p["mode"]} for p in plats],
            "worker": {"alive": bool(worker["n"]), "count": worker["n"], "last_heartbeat": worker["last"]}, "counts": counts, "next_scheduled": next_up,
            "accounts": accounts, "success_7d": success, "error_classes": errors, "quota": quota, "attention": attention,
            "metrics": {"pending": m["pending"], "problems": m["problems"], "last_checked": m["last"]}, "licence_blocking": lic["blocking"], "alerts": alerts}


@router.get("/publishing/monitor")
def monitor(user=Depends(require_publisher)):
    with db.conn() as c:
        return build_monitor(c)


@router.get("/publishing/monitor/badge")
def monitor_badge(user=Depends(require_publisher)):
    """Tiny version for the red/amber dot in the menu."""
    with db.conn() as c:
        al = build_monitor(c)["alerts"]
    return {"bad": sum(1 for a in al if a["level"] == "bad"), "warn": sum(1 for a in al if a["level"] == "warn")}
