"""Reads views / likes / comments back from the platforms for posts AirCast published.

Read-only: nothing here ever changes a publication's state or posts anything. A problem (permission missing, post deleted, rate limit)
is written next to the numbers (metrics_status / metrics_detail) and shown on the dashboard; it never fails a publication.

When: a few readings in the first hours, then fewer (see metrics_calc.DEFAULT_CHECKPOINTS), up to day 30. Each platform can have its own
list in Admin -> Publishing (setting metrics_checkpoints_h), or switch reading off (metrics_enabled). X bills per post read, so a shorter list
for X saves money.

Platform notes (checked 2026-12-17, see docs/PUBLISHING.md): YouTube videos.list (1 quota unit per call, 50 videos per call, the
youtube.readonly scope is already requested). Instagram media insights need instagram_manage_insights; Facebook video insights need
read_insights. Without them, likes and comments still work and views show as unavailable. Set AIRCAST_META_ANALYTICS=true and reconnect
the Meta accounts to ask for those permissions.
"""
import json
import logging
from datetime import timedelta
from types import SimpleNamespace

from .. import db
from ..config import get_settings
from . import metrics_calc as mc
from . import meta as M
from . import oauth, publisher
from .base import json_of, now, request
from .errors import QuotaExceeded, RateLimited, Rejected, TokenExpired, Transient
from .youtube import _quota_hint

log = logging.getLogger("aircast.metrics")
YT_VIDEOS = "https://www.googleapis.com/youtube/v3/videos"
X_TWEETS = "https://api.x.com/2/tweets"
FB_VIEW_METRICS = ["fb_reels_total_plays", "blue_reels_play_count"]
IG_METRICS = ["views", "reach", "likes", "comments", "shares", "saved"]
NEED_META_PERM = ("Views need the analytics permission. Set AIRCAST_META_ANALYTICS=true, restart, and reconnect this account "
                  "(Admin -> Publishing). Likes and comments are still shown.")


def checkpoints_for(cfg):
    return mc.parse_checkpoints(cfg.get("metrics_checkpoints_h") or get_settings().metrics_checkpoints_h)


# ---------------------------------------------------------------------------------------------------- platform readers
# Each returns {publication_id: (status, metrics_or_None, detail)}; status: ok | partial | not_found | unavailable
def _yt(ctx, pubs):
    out = {}
    for i in range(0, len(pubs), 50):
        batch = pubs[i:i + 50]
        r = request(ctx, "GET", YT_VIDEOS, quota_hint=_quota_hint, headers={"Authorization": "Bearer " + ctx.tokens.access()},
                    params={"part": "statistics", "id": ",".join(p["external_id"] for p in batch), "maxResults": 50})
        items = {it.get("id"): it for it in (json_of(r).get("items") or [])}
        for p in batch:
            it = items.get(p["external_id"])
            out[p["id"]] = ("ok", mc.from_youtube(it), "") if it else ("not_found", None, "YouTube did not return this video (deleted or unavailable).")
    return out


def _x(ctx, pubs):
    out = {}
    for i in range(0, len(pubs), 100):
        batch = pubs[i:i + 100]
        r = request(ctx, "GET", X_TWEETS, headers={"Authorization": "Bearer " + ctx.tokens.access()},
                    params={"ids": ",".join(p["external_id"] for p in batch), "tweet.fields": "public_metrics"})
        items = {t.get("id"): t for t in (json_of(r).get("data") or [])}
        for p in batch:
            t = items.get(p["external_id"])
            out[p["id"]] = ("ok", mc.from_x(t), "") if t else ("not_found", None, "X did not return this post (deleted or unavailable).")
    return out


def _fb(ctx, pubs):
    out = {}
    for p in pubs:
        vid = p["external_id"]
        try:
            edges = json_of(M.graph(ctx, "GET", vid, params={"fields": "likes.summary(true).limit(0),comments.summary(true).limit(0)"}))
        except Rejected as e:
            out[p["id"]] = ("unavailable", None, str(e)[:250])
            continue
        ins = {}
        for name in FB_VIEW_METRICS + ["post_video_likes_by_reaction_type"]:
            try:
                ins.update(mc.insights_values(json_of(M.graph(ctx, "GET", vid + "/video_insights", params={"metric": name}))))
            except Rejected:
                continue                      # a metric Meta retired or a missing permission: try the next one
        m = mc.from_facebook(ins, FB_VIEW_METRICS, edges)
        out[p["id"]] = ("ok", m, "") if m["views"] is not None else ("partial", m, NEED_META_PERM)
    return out


def _ig(ctx, pubs):
    out = {}
    for p in pubs:
        mid, fields, ins = p["external_id"], {}, {}
        try:
            fields = json_of(M.graph(ctx, "GET", mid, params={"fields": "like_count,comments_count"}))
        except Rejected as e:
            out[p["id"]] = ("unavailable", None, str(e)[:250])
            continue
        try:
            ins = mc.insights_values(json_of(M.graph(ctx, "GET", mid + "/insights", params={"metric": ",".join(IG_METRICS)})))
        except Rejected:
            for name in IG_METRICS:           # one retired/unsupported metric must not hide the others
                try:
                    ins.update(mc.insights_values(json_of(M.graph(ctx, "GET", mid + "/insights", params={"metric": name}))))
                except Rejected:
                    continue
        m = mc.from_instagram(ins, fields)
        if m["views"] is not None:
            out[p["id"]] = ("ok", m, "")
        else:
            out[p["id"]] = ("partial", m, NEED_META_PERM + " (Instagram can also take up to 48 hours to report views.)")
    return out


FETCH = {"youtube": _yt, "facebook": _fb, "instagram": _ig, "x": _x}


# ---------------------------------------------------------------------------------------------------- bookkeeping
def _push(pubs, delta, status=None, detail=None):
    """Try again later without touching the numbers already stored."""
    with db.conn() as c:
        for p in pubs:
            c.execute("UPDATE publications SET metrics_next_at=now() + make_interval(secs => %s), metrics_status=COALESCE(%s, metrics_status), "
                      "metrics_detail=COALESCE(%s, metrics_detail) WHERE id=%s", (float(delta), status, detail, p["id"]))


def _record(pub, status, m, detail, cps):
    t = now()
    fin = pub["finished_at"]
    nxt = mc.next_due(fin, t, cps) if fin else None
    with db.conn() as c:
        if m and any(v is not None for v in m.values()):
            c.execute("INSERT INTO publication_metrics(publication_id, age_hours, views, likes, comments, shares, saves, reach, raw) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (pub["id"], (t - fin).total_seconds() / 3600 if fin else None, m["views"], m["likes"], m["comments"], m["shares"],
                       m["saves"], m["reach"], json.dumps(m)))
        c.execute("UPDATE publications SET metrics_checked_at=now(), metrics_status=%s, metrics_detail=%s, metrics_next_at=%s WHERE id=%s",
                  (status, (detail or "")[:300] or None, nxt, pub["id"]))


def _stop(pubs, status, detail):
    with db.conn() as c:
        for p in pubs:
            c.execute("UPDATE publications SET metrics_checked_at=now(), metrics_status=%s, metrics_detail=%s, metrics_next_at=NULL WHERE id=%s",
                      (status, detail, p["id"]))


def _sync_account(pubs):
    s = get_settings()
    platform, aid = pubs[0]["platform"], pubs[0]["account_id"]
    with db.conn() as c:
        acc = c.execute("SELECT * FROM platform_accounts WHERE id=%s", (aid,)).fetchone()
        plat = c.execute("SELECT * FROM publishing_platforms WHERE platform=%s", (platform,)).fetchone()
    if not acc or acc["deleted_at"] or not acc["enabled"] or not plat:
        return _stop(pubs, "unavailable", "The account was removed or disabled, so the numbers can no longer be read.")
    cfg = publisher.merged_cfg(platform, plat["config"], acc["config"])
    if not cfg.get("metrics_enabled", True):
        return _stop(pubs, "unavailable", "Reading numbers is switched off for %s (Admin -> Publishing)." % platform)
    if plat["mode"] == "off":
        return _push(pubs, 3600)                                    # publishing is switched off: wait, do not talk to the platform
    if not acc["credentials_enc"] or acc["credential_status"] in ("reauth_required", "revoked"):
        return _push(pubs, 6 * 3600, "unavailable", "The account must be reconnected (Admin -> Publishing) before numbers can be read.")
    cps = checkpoints_for(cfg)
    http = publisher.HTTP_FACTORY()
    tokens = oauth.TokenProvider(acc, http)
    ctx = SimpleNamespace(http=http, tokens=tokens, cfg=cfg)
    try:
        for attempt in (1, 2):
            try:
                res = FETCH[platform](ctx, pubs)
                break
            except TokenExpired:
                if attempt == 1:
                    tokens.refresh()
                    continue
                raise
    except TokenExpired as e:
        oauth.set_status(aid, "reauth_required", str(e))
        return _push(pubs, 6 * 3600, "unavailable", "The platform rejected the account's access. Reconnect it in Admin -> Publishing.")
    except (RateLimited, QuotaExceeded) as e:
        return _push(pubs, max(300, e.retry_after))
    except Transient:
        return _push(pubs, 1800)
    except Rejected as e:
        return _push(pubs, 6 * 3600, "unavailable", str(e)[:250])
    except Exception:
        log.exception("reading numbers for account %s failed", aid)
        return _push(pubs, 3600)
    finally:
        try:
            http.close()
        except Exception:
            pass
    for p in pubs:
        status, m, detail = res.get(p["id"], ("unavailable", None, "no answer for this post"))
        _record(p, status, m, detail, cps)
    return len(pubs)


def sync_due(limit=100):
    """Read the numbers of every published post that is due. Returns how many were read."""
    s = get_settings()
    if not s.metrics_enabled:
        return 0
    with db.conn() as c:
        glob = c.execute("SELECT value FROM system_state WHERE key='publishing'").fetchone()
        if not (glob and glob["value"].get("enabled")):
            return 0
        rows = c.execute("SELECT id, platform, account_id, external_id, finished_at FROM publications WHERE state='published' AND mode='live' "
                         "AND metrics_next_at IS NOT NULL AND metrics_next_at <= now() ORDER BY metrics_next_at LIMIT %s", (limit,)).fetchall()
    noid = [r for r in rows if not r["external_id"]]
    if noid:
        _stop(noid, "no_id", "The post's id is not known (it was confirmed by hand without one), so its numbers cannot be read.")
    by_acc = {}
    for r in rows:
        if r["external_id"]:
            by_acc.setdefault(r["account_id"], []).append(r)
    done = 0
    for pubs in by_acc.values():
        try:
            done += _sync_account(pubs) or 0
        except Exception:
            log.exception("metrics sync failed")
    return done


def loop(stop):
    """Own thread in the worker: reading numbers involves slow web calls and must never delay the job heartbeat."""
    s = get_settings()
    while not stop.is_set():
        try:
            n = sync_due()
            if n:
                log.info("read the numbers of %d post(s)", n)
        except Exception:
            log.exception("metrics loop failed")
        stop.wait(max(30, s.metrics_poll_s))
