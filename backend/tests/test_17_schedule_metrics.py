"""1.10: scheduled publishing, performance numbers read back from the platforms, dashboard and publishing monitor.

Platforms are faked (tests/fakeplatforms.py). These tests use the accounts that test_06_publishing creates, so run the whole suite
(or at least test_06 and this file together)."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import db
from app.config import get_settings
from app.publishing import metrics, metrics_calc, publisher
from .conftest import drain_jobs
from .fakeplatforms import Fake
from .test_06_publishing import ACC, approved, client, pubs


def iso(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def schedule(c, eid, acct, when):
    return c.post("/api/exports/%d/publish" % eid, json={"targets": [{"account_id": ACC[acct]}], "scheduled_at": when})


def all_pubs(c, eid):
    return c.get("/api/exports/%d/publications" % eid).json()["items"]        # newest first, cancelled ones included


@pytest.fixture(scope="module")
def fake():
    f = Fake()
    f.valid_tokens |= {"yt-token-2", "x-token-2", "x-token-3", "fb-token", "ig-token"}
    mp = pytest.MonkeyPatch()
    mp.setattr(publisher, "HTTP_FACTORY", lambda: httpx.Client(transport=f.transport(), timeout=10))
    yield f
    mp.undo()


@pytest.fixture(scope="module", autouse=True)
def setup(fake):
    if not ACC:
        pytest.skip("run together with test_06_publishing (it creates the platform accounts)")
    ad = client("admin1")
    assert ad.put("/api/admin/publishing/global", json={"enabled": True}).status_code == 200
    for plat in ACC:
        assert ad.put("/api/admin/publishing/platforms/%s" % plat, json={"mode": "live", "config": {}}).status_code == 200
    fut = iso(hours=1)                                    # known-good credentials: earlier tests may have rotated them
    for plat, tok, ref in (("youtube", "yt-token", "yt-refresh"), ("x", "x-token", "x-refresh"), ("facebook", "fb-token", None), ("instagram", "ig-token", None)):
        r = ad.put("/api/admin/publishing/accounts/%d/credentials" % ACC[plat], json={"access_token": tok, "refresh_token": ref, "expires_at": fut if ref else None})
        assert r.status_code == 200, r.text
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6, \"_chunk_mb\": 0}'")
        c.execute("UPDATE platform_accounts SET enabled=true, credential_status='ok', status_detail=NULL WHERE deleted_at IS NULL")
    yield


# ------------------------------------------------------------------------------------------------ pure helpers
def test_reading_schedule_and_parsing():
    cp = metrics_calc.parse_checkpoints("1,6,24")
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    assert metrics_calc.first_due(t0, cp) == t0 + timedelta(hours=1)
    assert metrics_calc.next_due(t0, t0 + timedelta(hours=2), cp) == t0 + timedelta(hours=6)
    assert metrics_calc.next_due(t0, t0 + timedelta(hours=30), cp) is None
    m = metrics_calc.from_x({"public_metrics": {"impression_count": 1000, "like_count": 50, "retweet_count": 4, "quote_count": 1}})
    assert m["views"] == 1000 and m["shares"] == 5 and metrics_calc.engagement_rate(m) == 5.5
    assert metrics_calc.engagement_rate({"views": 0, "likes": 5}) is None


# ------------------------------------------------------------------------------------------------ scheduling
def test_schedule_validation():
    ap = client("appr")
    eid = approved("T17 schedule validation")
    url, tgt = "/api/exports/%d/publish" % eid, [{"account_id": ACC["youtube"]}]
    assert ap.post(url, json={"targets": tgt, "scheduled_at": "2030-01-01T10:00:00"}).status_code == 422          # no time zone
    r = ap.post(url, json={"targets": tgt, "scheduled_at": iso(seconds=5)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "schedule_too_soon"
    r = ap.post(url, json={"targets": tgt, "scheduled_at": iso(days=get_settings().schedule_max_days + 5)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "schedule_too_far"
    assert all_pubs(ap, eid) == []                                                                                 # nothing was created


def test_scheduled_post_waits_then_posts(fake):
    ap, ed = client("appr"), client("ed1")
    eid = approved("T17 scheduled post")
    v0 = len(fake.videos)
    assert schedule(ed, eid, "youtube", iso(hours=1)).status_code == 403                                           # editors cannot schedule either
    r = schedule(ap, eid, "youtube", iso(hours=1))
    assert r.status_code == 201, r.text
    drain_jobs()                                                                                                   # not due: nothing may be sent
    p = pubs(ap, eid)["youtube"]
    pid = p["id"]
    assert p["state"] == "queued" and p["scheduled"] is True and p["scheduled_at"] and len(fake.videos) == v0
    cal = ap.get("/api/publishing/calendar", params={"start": iso(days=-1), "end": iso(days=3)}).json()["items"]
    assert any(i["id"] == pid and i["scheduled"] for i in cal)
    mon = ap.get("/api/publishing/monitor").json()
    assert mon["counts"]["scheduled"] >= 1 and any(n["id"] == pid for n in mon["next_scheduled"])
    assert ed.get("/api/publishing/monitor").status_code == 403                                                     # the monitor is for publishers
    # reschedule: the job moves with it
    new = datetime.now(timezone.utc) + timedelta(hours=3)
    assert ap.post("/api/publications/%d/reschedule" % pid, json={"scheduled_at": iso(seconds=5)}).status_code == 422
    assert ed.post("/api/publications/%d/reschedule" % pid, json={"scheduled_at": new.isoformat()}).status_code == 403
    assert ap.post("/api/publications/%d/reschedule" % pid, json={"scheduled_at": new.isoformat()}).status_code == 200
    with db.conn() as c:
        row = c.execute("SELECT j.run_after, p.scheduled_at FROM publications p JOIN jobs j ON j.id=p.job_id WHERE p.id=%s", (pid,)).fetchone()
    assert abs((row["run_after"] - new).total_seconds()) < 2 and row["scheduled_at"] == row["run_after"]
    # publish now
    assert ap.post("/api/publications/%d/publish-now" % pid).status_code == 200
    drain_jobs()
    p = pubs(ap, eid)["youtube"]
    assert p["state"] == "published" and p["scheduled"] is False and len(fake.videos) == v0 + 1
    with db.conn() as c:
        assert c.execute("SELECT metrics_next_at FROM publications WHERE id=%s", (pid,)).fetchone()["metrics_next_at"] is not None
    assert ap.post("/api/publications/%d/reschedule" % pid, json={"scheduled_at": new.isoformat()}).status_code == 409   # already posted


def test_cancel_scheduled_post(fake):
    ap = client("appr")
    eid = approved("T17 cancel scheduled")
    t0 = len(fake.x_tweets)
    assert schedule(ap, eid, "x", iso(hours=2)).status_code == 201
    pid = all_pubs(ap, eid)[0]["id"]
    assert ap.post("/api/publications/%d/cancel" % pid).status_code == 200
    drain_jobs()
    assert all_pubs(ap, eid)[0]["state"] == "cancelled" and len(fake.x_tweets) == t0


def test_abort_all_scheduled_posts_of_an_export(fake):
    ap = client("appr")
    eid = approved("T17 abort scheduled")
    v0, t0 = len(fake.videos), len(fake.x_tweets)
    assert schedule(ap, eid, "youtube", iso(hours=2)).status_code == 201
    assert schedule(ap, eid, "x", iso(hours=3)).status_code == 201
    r = ap.post("/api/exports/%d/publications/abort-scheduled" % eid)
    assert r.status_code == 200 and r.json() == {"aborted": 2}, r.text
    drain_jobs()
    assert {p["state"] for p in all_pubs(ap, eid)} == {"cancelled"} and len(fake.videos) == v0 and len(fake.x_tweets) == t0
    cal = ap.get("/api/publishing/calendar", params={"start": iso(days=-1), "end": iso(days=3)}).json()["items"]
    assert not any(i["export_id"] == eid for i in cal)                                                          # aborted posts leave the calendar
    assert ap.post("/api/exports/%d/publications/abort-scheduled" % eid).json() == {"aborted": 0}              # nothing left to abort
    assert client("ed1").post("/api/exports/%d/publications/abort-scheduled" % eid).status_code == 403         # editors cannot


def test_missed_schedule_is_not_posted_silently(fake):
    ap = client("appr")
    eid = approved("T17 missed schedule")
    v0 = len(fake.videos)
    assert schedule(ap, eid, "youtube", iso(hours=1)).status_code == 201
    pid = all_pubs(ap, eid)[0]["id"]
    with db.conn() as c:                                          # AirCast was off for hours: the scheduled time is long gone
        c.execute("UPDATE publications SET scheduled_at = now() - interval '3 hours' WHERE id=%s", (pid,))
        c.execute("UPDATE jobs SET run_after = now() - interval '3 hours' WHERE id=(SELECT job_id FROM publications WHERE id=%s)", (pid,))
    drain_jobs()
    p = all_pubs(ap, eid)[0]
    assert p["state"] == "failed" and p["error_class"] == "missed_schedule" and len(fake.videos) == v0, p
    assert ap.post("/api/publications/%d/retry" % pid).status_code == 200                                          # "Post now"
    drain_jobs()
    assert pubs(ap, eid)["youtube"]["state"] == "published" and len(fake.videos) == v0 + 1


def test_editing_after_approval_cancels_scheduled_post(fake):
    ap, ed = client("appr"), client("ed1")
    eid = approved("T17 edited after scheduling")
    v0 = len(fake.videos)
    assert schedule(ap, eid, "youtube", iso(hours=2)).status_code == 201
    assert ed.patch("/api/exports/%d/metadata" % eid, json={"title": "changed after scheduling"}).status_code == 200
    p = all_pubs(ap, eid)[0]
    assert p["state"] == "cancelled" and p["error_class"] == "review_reset", p
    drain_jobs()
    assert len(fake.videos) == v0


# ------------------------------------------------------------------------------------------------ performance numbers
def make_due(*pids):
    with db.conn() as c:
        c.execute("UPDATE publications SET metrics_next_at = now() - interval '1 minute', metrics_checked_at = NULL WHERE id = ANY(%s)", (list(pids),))


def test_numbers_are_read_back_from_youtube_and_x(fake):
    ap = client("appr")
    eid = approved("T17 numbers")
    assert ap.post("/api/exports/%d/publish" % eid, json={"targets": [{"account_id": ACC["youtube"]}, {"account_id": ACC["x"]}]}).status_code == 201
    drain_jobs()
    p = pubs(ap, eid)
    vid, tid = p["youtube"]["external_id"], p["x"]["external_id"]
    fake.yt_stats[vid] = {"viewCount": "1200", "likeCount": "55", "commentCount": "3"}
    fake.x_metrics[tid] = {"impression_count": 900, "like_count": 20, "reply_count": 2, "retweet_count": 4, "quote_count": 1, "bookmark_count": 3}
    make_due(p["youtube"]["id"], p["x"]["id"])
    assert metrics.sync_due() >= 2
    yt = ap.get("/api/publications/%d/metrics" % p["youtube"]["id"]).json()
    assert yt["status"] == "ok" and len(yt["points"]) == 1 and yt["points"][0]["views"] == 1200 and yt["points"][0]["likes"] == 55
    xx = ap.get("/api/publications/%d/metrics" % p["x"]["id"]).json()["points"][0]
    assert xx["views"] == 900 and xx["shares"] == 5 and xx["saves"] == 3
    shown = pubs(ap, eid)["youtube"]["metrics"]                                                                      # the export page shows them too
    assert shown["views"] == 1200 and shown["comments"] == 3
    assert ap.post("/api/publications/%d/metrics/refresh" % p["youtube"]["id"]).status_code == 409                  # read a moment ago
    # a second reading adds a point (growth over time) and keeps the latest
    fake.yt_stats[vid] = {"viewCount": "5000", "likeCount": "80", "commentCount": "9"}
    make_due(p["youtube"]["id"])
    metrics.sync_due()
    pts = ap.get("/api/publications/%d/metrics" % p["youtube"]["id"]).json()["points"]
    assert [x["views"] for x in pts] == [1200, 5000]
    assert pubs(ap, eid)["youtube"]["metrics"]["views"] == 5000
    pytest.NUMBERS_EXPORT = eid


def test_instagram_without_analytics_permission_still_shows_likes(fake):
    ap = client("appr")
    eid = approved("T17 instagram numbers")
    assert ap.post("/api/exports/%d/publish" % eid, json={"targets": [{"account_id": ACC["instagram"]}]}).status_code == 201
    drain_jobs()
    p = pubs(ap, eid)["instagram"]
    mid = p["external_id"]
    fake.ig_stats[mid] = {"likes": 40, "comments": 5, "views": 700, "reach": 500}
    fake.ig_insights_forbidden = True
    make_due(p["id"])
    metrics.sync_due()
    m = ap.get("/api/publications/%d/metrics" % p["id"]).json()
    assert m["status"] == "partial" and "AIRCAST_META_ANALYTICS" in m["detail"]
    assert m["points"][0]["likes"] == 40 and m["points"][0]["comments"] == 5 and m["points"][0]["views"] is None
    fake.ig_insights_forbidden = False                                                                              # permission granted later
    make_due(p["id"])
    metrics.sync_due()
    m = ap.get("/api/publications/%d/metrics" % p["id"]).json()
    assert m["status"] == "ok" and m["points"][-1]["views"] == 700 and m["points"][-1]["reach"] == 500


def test_numbers_are_never_read_when_publishing_is_off(fake):
    ap, ad = client("appr"), client("admin1")
    eid = approved("T17 paused numbers")
    assert ap.post("/api/exports/%d/publish" % eid, json={"targets": [{"account_id": ACC["youtube"]}]}).status_code == 201
    drain_jobs()
    p = pubs(ap, eid)["youtube"]
    make_due(p["id"])
    n0 = fake.count("GET .*/youtube/v3/videos")
    ad.put("/api/admin/publishing/global", json={"enabled": False})
    try:
        assert metrics.sync_due() == 0 and fake.count("GET .*/youtube/v3/videos") == n0
    finally:
        ad.put("/api/admin/publishing/global", json={"enabled": True})


# ------------------------------------------------------------------------------------------------ dashboard and monitor
def test_dashboard_scope_and_totals():
    ad, ed = client("admin1"), client("ed1")
    s = ad.get("/api/analytics/summary", params={"days": 30, "tz": "Asia/Kolkata"}).json()
    assert s["scope"] == "all" and s["totals"]["published"] >= 3 and s["totals"]["views"] >= 1200
    assert s["top"] and s["top"][0]["views"] >= s["top"][-1]["views"]
    assert any(e["clips_made"] >= 1 for e in s["editors"])
    assert ad.get("/api/analytics/summary", params={"days": 30, "mine": True}).json()["scope"] == "mine"
    e = ed.get("/api/analytics/summary", params={"days": 30}).json()                                                  # an editor sees only their own clips
    assert e["scope"] == "mine" and e["editors"] == [] and e["approvers"] == []
    assert ad.get("/api/analytics/summary", params={"days": 30, "tz": "Not/AZone"}).status_code == 200              # a bad zone falls back to UTC
    assert ad.get("/api/analytics/summary", params={"days": 0}).status_code == 422


def test_monitor_reports_problems():
    ad = client("admin1")
    with db.conn() as c:
        c.execute("UPDATE platform_accounts SET credential_status='reauth_required', status_detail='test: token revoked' WHERE id=%s", (ACC["x"],))
    try:
        m = ad.get("/api/publishing/monitor").json()
        assert any(a["code"] == "account_reconnect" and a["level"] == "bad" for a in m["alerts"])
        assert any(a["id"] == ACC["x"] and a["health"] == "bad" for a in m["accounts"])
        b = ad.get("/api/publishing/monitor/badge").json()
        assert b["bad"] >= 1
    finally:
        with db.conn() as c:
            c.execute("UPDATE platform_accounts SET credential_status='ok', status_detail=NULL WHERE id=%s", (ACC["x"],))
    m = ad.get("/api/publishing/monitor").json()
    assert {"counts", "accounts", "quota", "success_7d", "attention", "metrics", "worker"} <= set(m)
