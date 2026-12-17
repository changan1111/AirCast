"""Runs ONE publication: safety checks, dry-run, live upload with resume, error classification, state recording.

Rules that prevent duplicate posts:
  1. A unique index allows only one live publication per (export, account).
  2. Every irreversible-step receipt (session/container/media/tweet id) is saved the moment it is known.
  3. A retry first asks the platform what already happened (resumable session status, container status, video status)
     and continues; it never starts over blindly.
  4. If a step's outcome cannot be established (X post creation, Instagram match) the publication becomes NEEDS_ATTENTION
     and only a person can resolve it.
"""
import json
import logging
import os
from datetime import timedelta

from .. import db
from .. import license as L
from ..config import get_settings
from . import metrics_calc, oauth, rules
from .base import Ctx, make_http, now
from .errors import (Ambiguous, Cancelled, Invalid, PublishError, QuotaExceeded, RateLimited, Rejected, TokenExpired, Transient)
from .registry import adapter

log = logging.getLogger("aircast.publisher")
HTTP_FACTORY = make_http        # tests replace this to inject a mock platform


class JobRetry(Exception):
    pass


class JobFail(Exception):
    pass


class JobDefer(Exception):
    def __init__(self, seconds, msg):
        super().__init__(msg)
        self.seconds = seconds


class JobCancelled(Exception):
    pass


def export_view(ex):
    return dict(ex)


def merged_cfg(platform, platform_cfg, account_cfg):
    cfg = rules.effective(platform, platform_cfg, account_cfg)
    s = get_settings()
    cfg.setdefault("_graph_version", s.graph_version)
    cfg.setdefault("_chunk_mb", s.upload_chunk_mb)
    return cfg


def _upd(pub_id, **fields):
    sets, vals = [], []
    for k, v in fields.items():
        if k in ("warnings", "metadata", "state_data"):
            v = json.dumps(v)
        sets.append("%s=%%s" % k)
        vals.append(v)
    with db.conn() as c:
        c.execute("UPDATE publications SET %s WHERE id=%%s" % ", ".join(sets), vals + [pub_id])


def _load(pub_id):
    with db.conn() as c:
        pub = c.execute("SELECT * FROM publications WHERE id=%s", (pub_id,)).fetchone()
        if not pub:
            return None
        ex = c.execute("SELECT * FROM exports WHERE id=%s", (pub["export_id"],)).fetchone()
        acc = c.execute("SELECT * FROM platform_accounts WHERE id=%s", (pub["account_id"],)).fetchone()
        plat = c.execute("SELECT * FROM publishing_platforms WHERE platform=%s", (pub["platform"],)).fetchone()
        glob = c.execute("SELECT value FROM system_state WHERE key='publishing'").fetchone()
    return pub, ex, acc, plat, bool(glob and glob["value"].get("enabled"))


def execute(pub_id, is_cancelled, job_progress):
    loaded = _load(pub_id)
    if not loaded:
        raise JobFail("publication not found")
    pub, ex, acc, plat, enabled = loaded
    s = get_settings()
    if pub["state"] in ("published", "cancelled", "dry_run_done"):
        return {"skipped": pub["state"]}
    # ---- a scheduled post whose time passed long ago (AirCast was off, publishing was switched off) is NOT posted silently:
    #      stale news at the wrong hour is worse than a clear message. A person can "Publish now" or reschedule.
    if pub["scheduled_at"] and not pub["attempts"] and pub["state"] in ("queued", "waiting"):
        late_min = (now() - pub["scheduled_at"]).total_seconds() / 60
        if late_min > s.schedule_late_grace_min:
            _upd(pub_id, state="failed", finished_at=now(), error_class="missed_schedule",
                 last_error="This post was scheduled for %s but could not be posted for %d minutes (AirCast was not running, or publishing was switched off). "
                            "Use Retry to post it now, or schedule it again." % (pub["scheduled_at"].strftime("%Y-%m-%d %H:%M UTC"), int(late_min)))
            raise JobFail("missed schedule")
        with db.conn() as c:                                     # a lapsed licence switches publishing off for scheduled posts too
            lic = L.current(c)
        if lic["blocking"]:
            _upd(pub_id, state="waiting", error_class="license", last_error="the licence has lapsed: publishing is paused (will resume when it is renewed)")
            raise JobDefer(600, "licence lapsed")
    # ---- switches are checked again at run time: an administrator can stop work that is already queued
    if not enabled or plat["mode"] == "off" or (pub["mode"] == "live" and plat["mode"] != "live"):
        _upd(pub_id, state="waiting", last_error="publishing is switched off by an administrator (will resume when enabled)", error_class="disabled")
        raise JobDefer(300, "publishing disabled")
    if acc is None or acc["deleted_at"] or not acc["enabled"]:
        _upd(pub_id, state="failed", finished_at=now(), error_class="validation", last_error="the target account was disabled or removed")
        raise JobFail("account disabled")
    if ex["state"] != "ready" or ex["review_state"] != "approved" or not ex["output_path"] or not os.path.exists(ex["output_path"]):
        _upd(pub_id, state="failed", finished_at=now(), error_class="validation", last_error="the export is no longer ready and approved (edited or expired after approval?)")
        raise JobFail("export not approved/ready")
    ad = adapter(pub["platform"])
    cfg = merged_cfg(pub["platform"], plat["config"], acc["config"])
    issues = [i for i in ad.preflight(export_view(ex), cfg) if i.level == "error"]
    if issues:
        _upd(pub_id, state="failed", finished_at=now(), error_class="validation", last_error="; ".join(i.message for i in issues))
        raise JobFail("preflight failed")
    with db.conn() as c:
        c.execute("UPDATE publications SET attempts=attempts+1, state='running', started_at=COALESCE(started_at, now()) WHERE id=%s", (pub_id,))
    if pub["mode"] == "dry_run":
        _upd(pub_id, state="dry_run_done", finished_at=now(), last_error=None, error_class=None,
             warnings=["DRY RUN: nothing was sent to %s. Checks passed; the metadata below is exactly what would be sent." % pub["platform"]])
        return {"dry_run": True}
    http = HTTP_FACTORY()
    tokens = oauth.TokenProvider(acc, http)
    thumb = ex["thumbnail_path"] if ex["thumbnail_path"] and os.path.exists(ex["thumbnail_path"]) else None
    pub_row = dict(pub)
    pub_row["state_data"] = (_load(pub_id)[0]["state_data"] or {})

    def saver(state):
        _upd(pub_id, state_data=state)

    ctx = Ctx(pub_row, acc, ex, http, tokens, saver, is_cancelled, job_progress, ex["output_path"], thumb, cfg)
    try:
        for attempt in (1, 2):
            try:
                res = ad.publish(ctx)
                break
            except TokenExpired:
                if attempt == 1:
                    try:
                        tokens.refresh()
                        continue                     # one refresh, then retry from the saved state
                    except TokenExpired:
                        raise
                    except Exception:
                        raise
                raise
        done_at = now()
        first_read = (metrics_calc.first_due(done_at, metrics_calc.parse_checkpoints(cfg.get("metrics_checkpoints_h") or s.metrics_checkpoints_h))
                      if s.metrics_enabled and cfg.get("metrics_enabled", True) else None)
        _upd(pub_id, state="published", external_id=res.external_id, external_url=res.external_url, finished_at=done_at, last_error=None,
             error_class=None, warnings=res.warnings, next_run_at=None, metrics_next_at=first_read)
        oauth.set_status(acc["id"], oauth.expiry_status(oauth.load(acc["id"])), "last publish ok") if acc["credentials_enc"] else None
        return {"external_id": res.external_id, "url": res.external_url}
    except Cancelled:
        _upd(pub_id, state="cancelled", finished_at=now(), last_error="cancelled by user")
        raise JobCancelled()
    except TokenExpired as e:
        oauth.set_status(acc["id"], "reauth_required", str(e))
        _upd(pub_id, state="failed", finished_at=now(), error_class="token_expired", last_error=str(e) + " Reconnect the account in Admin → Publishing, then retry.")
        raise JobFail("token expired")
    except (QuotaExceeded, RateLimited) as e:
        waited = (now() - pub["created_at"]).total_seconds() / 3600
        if waited > s.publish_waiting_max_hours:
            _upd(pub_id, state="failed", finished_at=now(), error_class=e.error_class, last_error="gave up waiting after %d h: %s" % (s.publish_waiting_max_hours, e))
            raise JobFail("waited too long")
        _upd(pub_id, state="waiting", error_class=e.error_class, last_error="%s Will retry automatically in about %d min." % (e, int(e.retry_after // 60) + 1),
             next_run_at=now() + timedelta(seconds=e.retry_after))
        raise JobDefer(e.retry_after, str(e))
    except Ambiguous as e:
        _upd(pub_id, state="needs_attention", finished_at=now(), error_class="ambiguous", last_error=str(e))
        raise JobFail("needs attention")
    except Transient as e:
        _upd(pub_id, state="queued", error_class="transient", last_error=str(e))
        raise JobRetry(str(e))
    except (Rejected, Invalid) as e:
        _upd(pub_id, state="failed", finished_at=now(), error_class=e.error_class, last_error=str(e))
        raise JobFail(str(e))
    except PublishError as e:
        _upd(pub_id, state="failed", finished_at=now(), error_class=e.error_class, last_error=str(e))
        raise JobFail(str(e))
    finally:
        try:
            http.close()
        except Exception:
            pass
