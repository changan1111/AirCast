"""Phase 3: publishing. Platforms are faked (tests/fakeplatforms.py), so these tests prove OUR logic: switches, preflight,
credentials, resume, duplicate protection, ambiguity handling. Real-API conformance needs tools/publish_smoke_test.py."""
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app import crypto, db
from app.config import get_settings
from app.main import app
from app.publishing import oauth, publisher
from .conftest import drain_jobs, login, rec_id, wait_export
from .fakeplatforms import Fake

CHK = {"audio_video_checked": True, "thumbnail_checked": True, "title_checked": True, "crop_checked": True}
ACC = {}
OFF = [0]


def client(u):
    c = TestClient(app)
    login(c, u)
    return c


def tl(c, rid):
    return c.get("/api/recordings/%d/timeline" % rid).json()


@pytest.fixture(scope="module")
def fake():
    f = Fake()
    mp = pytest.MonkeyPatch()
    mp.setattr(publisher, "HTTP_FACTORY", lambda: httpx.Client(transport=f.transport(), timeout=10))
    yield f
    mp.undo()


@pytest.fixture(scope="module", autouse=True)
def platforms(fake):
    ad = client("admin1")
    assert ad.put("/api/admin/publishing/global", json={"enabled": True}).status_code == 200
    exp = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    spec = [("youtube", "UCtest123", "News channel", "yt-token", "yt-refresh"), ("facebook", "PAGE1", "News page", "fb-token", None),
            ("instagram", "IG1", "News IG", "ig-token", None), ("x", "123", "News X", "x-token", "x-refresh")]
    fake.valid_tokens.add("ig-token")
    for plat, ext, label, at, rt in spec:
        r = ad.post("/api/admin/publishing/accounts/manual", json={"platform": plat, "label": label, "external_id": ext, "access_token": at, "refresh_token": rt,
                                                                 "expires_at": exp if rt else None})
        assert r.status_code == 201, r.text
        ACC[plat] = r.json()["id"]
        assert ad.put("/api/admin/publishing/platforms/%s" % plat, json={"mode": "live", "config": {}}).status_code == 200
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6, \"_chunk_mb\": 0}'")
    yield ad


def approved(title, preset="vertical", frames=80):
    OFF[0] += 4
    ed, ap = client("ed1"), client("appr")
    a = rec_id("chunk_a.mxf")
    t = tl(ed, a)
    r = ed.post("/api/exports", json=dict(anchor_recording_id=a, in_frame=t["start"] + OFF[0], out_frame=t["start"] + OFF[0] + frames, preset=preset, title=title, name=title))
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    drain_jobs()
    e = wait_export(ed, eid, timeout=120)
    assert e["state"] == "ready", e
    assert ed.post("/api/exports/%d/submit" % eid, json=CHK).status_code == 200
    assert ap.post("/api/exports/%d/approve" % eid, json={}).status_code == 200
    return eid


def publish(c, eid, *accts, **over):
    return c.post("/api/exports/%d/publish" % eid, json={"targets": [dict(account_id=ACC[a], **over) for a in accts]})


def pubs(c, eid):
    items = c.get("/api/exports/%d/publications" % eid).json()["items"]      # newest first
    return {p["platform"]: p for p in reversed(items) if p["state"] != "cancelled"}                  # newest wins


def pub(c, eid, plat):
    return pubs(c, eid)[plat]


def sleep_backoff():
    time.sleep(1.4)


# =================================================================================== T13
@pytest.mark.acc("T13", "Publishing success on all four platforms", "approved 9:16 export published to YouTube, Facebook Reels, Instagram Reels and X (platform APIs faked)",
                 "each publication PUBLISHED with external id + URL; explicit YouTube privacy/made-for-kids/paid-placement; thumbnail set; caption/title/text mapped")
def test_publish_success(acc, fake):
    ap = client("appr")
    eid = approved("T13 Minister statement on flood relief")
    v0, f0, i0, x0 = len(fake.videos), len(fake.fb_published), len(fake.ig_media), len(fake.x_tweets)
    r = publish(ap, eid, "youtube", "facebook", "instagram", "x")
    assert r.status_code == 201, r.text
    drain_jobs()
    p = pubs(ap, eid)
    assert {k: v["state"] for k, v in p.items()} == {"youtube": "published", "facebook": "published", "instagram": "published", "x": "published"}, p
    assert len(fake.videos) == v0 + 1 and len(fake.fb_published) == f0 + 1 and len(fake.ig_media) == i0 + 1 and len(fake.x_tweets) == x0 + 1
    y = fake.videos[-1]
    assert y["meta"]["status"]["privacyStatus"] == "private" and y["meta"]["status"]["selfDeclaredMadeForKids"] is False
    assert y["meta"]["paidProductPlacementDetails"]["hasPaidProductPlacement"] is False and "paidProductPlacementDetails" in y["params"]["part"]
    assert y["meta"]["snippet"]["title"] == "T13 Minister statement on flood relief" and y["meta"]["snippet"]["categoryId"] == "25"
    assert fake.yt_thumbs[-1][0] == y["id"] and fake.yt_thumbs[-1][1] > 1000
    assert p["youtube"]["external_url"] == "https://youtu.be/%s" % y["id"]
    fbv = fake.fb_videos[fake.fb_published[-1]]
    assert fbv["meta"]["title"].startswith("T13") and fbv["meta"]["state"] == "PUBLISHED"
    ic = fake.ig_containers[sorted(fake.ig_containers)[-1]]
    assert ic["caption"].startswith("T13") and isinstance(ic["thumb_offset"], int) and ic["body"]["media_type"] == "REELS" and ic["body"]["upload_type"] == "resumable"
    assert fake.x_tweets[-1]["text"] == "T13 Minister statement on flood relief" and p["x"]["external_url"].endswith(fake.x_tweets[-1]["id"])
    assert all(v["external_id"] and v["external_url"].startswith("http") for v in p.values())
    ids = {k: v["external_id"] for k, v in p.items()}
    acc.actual = "4/4 published: %s; YouTube sent privacy=private, madeForKids=false, paidPlacement=false, thumbnail set; IG thumb_offset=%sms" % (ids, ic["thumb_offset"])
    pytest.T13_EXPORT = eid


# =================================================================================== switches / controls
@pytest.mark.acc("P3-01", "Publishing switches are under administrator control and nothing is published without approval",
                 "global off, platform off, dry-run, editor attempt, unapproved export, approval voided by an edit",
                 "all refused or simulated; dry-run sends zero requests to the platform")
def test_controls(acc, fake):
    ad, ap, ed = client("admin1"), client("appr"), client("ed1")
    eid = approved("P3-01 controls test")
    assert publish(ed, eid, "youtube").status_code == 403                                   # editors cannot publish
    ad.put("/api/admin/publishing/global", json={"enabled": False})
    r = publish(ap, eid, "youtube")
    assert r.status_code == 422 and r.json()["detail"]["problems"][0]["code"] == "publishing_disabled"
    assert ap.get("/api/publishing/targets").json()["platforms"][0]["mode"] == "off"
    ad.put("/api/admin/publishing/global", json={"enabled": True})
    ad.put("/api/admin/publishing/platforms/youtube", json={"mode": "off", "config": {}})
    assert publish(ap, eid, "youtube").json()["detail"]["problems"][0]["code"] == "platform_off"
    ad.put("/api/admin/publishing/platforms/youtube", json={"mode": "live", "config": {}})
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6, \"_chunk_mb\": 0}'")
    # dry run
    ad.put("/api/admin/publishing/platforms/instagram", json={"mode": "dry_run", "config": {}})
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0}' WHERE platform='instagram'")
    n0 = fake.count("facebook.com")
    r = publish(ap, eid, "instagram")
    assert r.status_code == 201 and r.json()["items"][0]["mode"] == "dry_run"
    drain_jobs()
    p = pub(ap, eid, "instagram")
    assert p["state"] == "dry_run_done" and "DRY RUN" in p["warnings"][0] and fake.count("facebook.com") == n0
    assert p["metadata"]["caption"].startswith("P3-01")
    ad.put("/api/admin/publishing/platforms/instagram", json={"mode": "live", "config": {}})
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6}' WHERE platform='instagram'")
    r = publish(ap, eid, "instagram")                                                        # dry runs never block a real publish
    assert r.status_code == 201 and r.json()["items"][0]["mode"] == "live"
    drain_jobs()
    assert pub(ap, eid, "instagram")["state"] == "published"
    # not approved
    a = rec_id("chunk_a.mxf")
    t = tl(ed, a)
    r = ed.post("/api/exports", json=dict(anchor_recording_id=a, in_frame=t["start"] + 150, out_frame=t["start"] + 190, preset="vertical", title="not approved"))
    drain_jobs()
    ex2 = wait_export(ed, r.json()["id"])
    r = publish(ap, ex2["id"], "youtube")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_approved"
    # approval voided by a later edit
    eid3 = approved("P3-01 voided approval")
    assert ed.patch("/api/exports/%d/metadata" % eid3, json={"title": "changed after approval"}).status_code == 200
    assert publish(ap, eid3, "youtube").status_code == 409
    acc.actual = "editor 403; global off -> publishing_disabled; platform off -> platform_off; dry_run -> dry_run_done with 0 requests; unapproved 409; edit after approval voids it (409)"


@pytest.mark.acc("P3-02", "Pre-flight blocks content the platform would reject", "landscape export to Reels, over-long title, X text limit, reel duration limit",
                 "blocked with a clear reason before anything is sent; limits are admin-configurable")
def test_preflight(acc, fake):
    ad, ap = client("admin1"), client("appr")
    eid = approved("P3-02 landscape export", preset="landscape")
    r = publish(ap, eid, "facebook", "instagram")
    assert r.status_code == 422 and {p["code"] for p in r.json()["detail"]["problems"]} == {"needs_vertical"}
    prev = ap.post("/api/exports/%d/publish/preview" % eid, json={"targets": [{"account_id": ACC["youtube"]}, {"account_id": ACC["facebook"]}]}).json()
    assert prev["ok"] is False and len(prev["targets"]) == 1 and prev["targets"][0]["metadata"]["privacy"] == "private"
    r = publish(ap, eid, "youtube", title="x" * 150)
    assert r.status_code == 422 and "title" in r.json()["detail"]["problems"][0]["message"].lower()
    ad.put("/api/admin/publishing/platforms/x", json={"mode": "live", "config": {"text_max": 10}})
    assert "text" in publish(ap, eid, "x").json()["detail"]["message"].lower()
    ad.put("/api/admin/publishing/platforms/x", json={"mode": "live", "config": {}})
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6}' WHERE platform='x'")
    eid2 = approved("P3-02 vertical duration")
    ad.put("/api/admin/publishing/platforms/facebook", json={"mode": "live", "config": {"reel_max_seconds": 2}})
    r = publish(ap, eid2, "facebook")
    assert r.status_code == 422 and "Reel length" in r.json()["detail"]["message"]
    ad.put("/api/admin/publishing/platforms/facebook", json={"mode": "live", "config": {}})
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6}' WHERE platform='facebook'")
    assert ad.put("/api/admin/publishing/platforms/youtube", json={"mode": "live", "config": {"typo_key": 1}}).status_code == 422
    assert ad.put("/api/admin/publishing/platforms/youtube", json={"mode": "live", "config": {"privacy": "everyone"}}).status_code == 422
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6, \"_chunk_mb\": 0}' WHERE platform='youtube'")
    n = len(fake.videos)
    assert publish(ap, eid2, "youtube").status_code == 201
    drain_jobs()
    assert len(fake.videos) == n + 1
    acc.actual = "needs_vertical x2, title_too_long, text_too_long, duration blocked before any request; unknown/invalid config keys rejected"


# =================================================================================== T14
@pytest.mark.acc("T14", "Publishing failure is isolated, reported and recoverable", "X rejects the post while YouTube succeeds; then the problem is fixed and the failed one retried",
                 "failed platform shows class+reason, is not retried blindly; other platform unaffected; retry resumes (media not re-uploaded) and posts exactly once")
def test_publish_failure(acc, fake):
    ap = client("appr")
    eid = approved("T14 failure isolation")
    fake.x_reject_text = "T14 failure"
    publish(ap, eid, "youtube", "x")
    drain_jobs()
    p = pubs(ap, eid)
    assert p["youtube"]["state"] == "published"
    assert p["x"]["state"] == "failed" and p["x"]["error_class"] == "platform_rejected" and "403" in p["x"]["last_error"] and p["x"]["attempts"] == 1
    with db.conn() as c:
        j = c.execute("SELECT state, attempts FROM jobs WHERE id=%s", (p["x"]["job_id"],)).fetchone()
    assert j["state"] == "failed" and j["attempts"] == 1
    media_before = len(fake.x_media)
    fake.x_reject_text = None
    assert ap.post("/api/publications/%d/retry" % p["x"]["id"]).status_code == 200
    drain_jobs()
    p = pubs(ap, eid)
    assert p["x"]["state"] == "published" and len(fake.x_media) == media_before          # resumed: no second media upload
    assert len([t for t in fake.x_tweets if t["text"].startswith("T14")]) == 1
    assert ap.post("/api/publications/%d/retry" % p["x"]["id"]).status_code == 409        # published: cannot be retried
    acc.actual = "X: failed/platform_rejected (attempts 1, no auto-retry) while YouTube published; after fix retry resumed without re-upload; exactly 1 post"


# =================================================================================== T15
@pytest.mark.acc("T15", "Token expiry: automatic refresh, rotation, and reconnect flow", "expired YouTube access token; X refresh-token rotation; refresh refused",
                 "refresh happens transparently and is persisted; single-use X refresh token rotated once; refused refresh -> reauth_required, new publishes blocked, reconnect + retry succeeds")
def test_token_expiry(acc, fake):
    ad, ap = client("admin1"), client("appr")
    # (a) expired access token, valid refresh token
    eid = approved("T15a expired access token")
    fake.valid_tokens.discard("yt-token")
    publish(ap, eid, "youtube")
    drain_jobs()
    assert pub(ap, eid, "youtube")["state"] == "published"
    assert oauth.load(ACC["youtube"])["access_token"] == "yt-token-2"
    # (b) X: proactive refresh with single-use refresh-token rotation
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    assert ad.put("/api/admin/publishing/accounts/%d/credentials" % ACC["x"], json={"access_token": "x-token", "refresh_token": "x-refresh", "expires_at": past}).status_code == 200
    eid = approved("T15b x refresh rotation")
    publish(ap, eid, "x")
    drain_jobs()
    assert pub(ap, eid, "x")["state"] == "published"
    cr = oauth.load(ACC["x"])
    assert cr["refresh_token"] == "x-refresh-2" and cr["access_token"] == "x-token-2" and fake.x_rotating_used == {"x-refresh"}
    # (c) refresh refused -> account must be reconnected
    assert ad.put("/api/admin/publishing/accounts/%d/credentials" % ACC["youtube"], json={"access_token": "yt-token-2", "refresh_token": "dead-refresh",
                                                                                         "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}).status_code == 200
    fake.valid_tokens.discard("yt-token-2")
    eid = approved("T15c refresh refused")
    publish(ap, eid, "youtube")
    drain_jobs()
    p = pub(ap, eid, "youtube")
    assert p["state"] == "failed" and p["error_class"] == "token_expired" and "Reconnect" in p["last_error"]
    st = ad.get("/api/admin/publishing/state").json()
    assert [a["credential_status"] for a in st["accounts"] if a["id"] == ACC["youtube"]] == ["reauth_required"]
    assert ad.get("/api/admin/status").json()["publishing"]["accounts_need_attention"] >= 1
    r = publish(ap, eid, "youtube")
    assert r.status_code == 422 and r.json()["detail"]["problems"][0]["code"] == "reauth_required"
    assert ap.post("/api/publications/%d/retry" % p["id"]).status_code == 409             # must reconnect first
    t = ad.post("/api/admin/publishing/accounts/%d/test" % ACC["youtube"]).json()
    assert t["ok"] is False and t["error_class"] == "token_expired"
    fake.valid_tokens.add("yt-good")
    assert ad.put("/api/admin/publishing/accounts/%d/credentials" % ACC["youtube"], json={"access_token": "yt-good"}).status_code == 200
    t = ad.post("/api/admin/publishing/accounts/%d/test" % ACC["youtube"]).json()
    assert t["ok"] is True and t["name"] == "Test Channel"
    v0 = len(fake.videos)
    assert ap.post("/api/publications/%d/retry" % p["id"]).status_code == 200
    drain_jobs()
    assert pub(ap, eid, "youtube")["state"] == "published" and len(fake.videos) == v0 + 1
    acc.actual = "(a) 401 -> refresh -> published, new token persisted; (b) X refresh rotated once (x-refresh -> x-refresh-2); (c) refresh refused -> reauth_required, creation blocked, retry blocked, reconnect -> retry published (1 video)"


# =================================================================================== T16
@pytest.mark.acc("T16", "Retry never duplicates a post", "network cut mid-upload, lost final responses (YouTube, Facebook, Instagram, X), concurrent requests, re-request after publish",
                 "uploads resume from the server's offset; lost responses are reconciled with the platform; unresolvable cases stop for a person; always at most one post")
def test_retry_without_duplicates(acc, fake):
    ad, ap, ed = client("admin1"), client("appr"), client("ed1")
    notes = []
    # --- YouTube: connection cut half-way through the upload
    eid = approved("T16 youtube cut")
    size = ed.get("/api/exports/%d" % eid).json()["output_size"]
    v0, b0 = len(fake.videos), fake.yt_bytes_received_total
    fake.yt_fail_once_after = size // 2
    publish(ap, eid, "youtube")
    drain_jobs()
    p = pub(ap, eid, "youtube")
    assert p["state"] == "queued" and "network" in p["last_error"] and p["attempts"] == 1
    sleep_backoff()
    drain_jobs()
    p = pub(ap, eid, "youtube")
    assert p["state"] == "published" and p["attempts"] == 2 and len(fake.videos) == v0 + 1
    assert fake.yt_bytes_received_total - b0 == size                       # every byte sent exactly once: resumed, not restarted
    notes.append("YouTube cut at %d%% resumed (%d bytes sent once)" % (50, size))
    # --- YouTube: all bytes arrived but the response was lost
    eid = approved("T16 youtube lost response")
    v0, s0 = len(fake.videos), len(fake.yt_sessions)
    fake.yt_lose_final_response = True
    publish(ap, eid, "youtube")
    drain_jobs()
    assert pub(ap, eid, "youtube")["state"] == "queued"
    sleep_backoff()
    drain_jobs()
    assert pub(ap, eid, "youtube")["state"] == "published" and len(fake.videos) == v0 + 1 and len(fake.yt_sessions) == s0 + 1
    notes.append("YouTube lost final response -> status query found the video (1 video, 1 session)")
    # --- Facebook: finish call succeeded but the response was lost
    eid = approved("T16 facebook lost finish")
    f0 = len(fake.fb_published)
    fake.fb_lose_finish_response = True
    publish(ap, eid, "facebook")
    drain_jobs()
    assert pub(ap, eid, "facebook")["state"] == "queued"
    sleep_backoff()
    drain_jobs()
    assert pub(ap, eid, "facebook")["state"] == "published" and len(fake.fb_published) == f0 + 1
    notes.append("Facebook lost finish -> status said published (1 reel)")
    # --- Instagram: media_publish succeeded, response lost -> reconcile
    eid = approved("T16 instagram lost publish")
    i0 = len(fake.ig_media)
    fake.ig_lose_publish_response = True
    publish(ap, eid, "instagram")
    drain_jobs()
    assert pub(ap, eid, "instagram")["state"] == "queued"
    sleep_backoff()
    drain_jobs()
    p = pub(ap, eid, "instagram")
    assert p["state"] == "published" and len(fake.ig_media) == i0 + 1 and p["external_url"].startswith("https://www.instagram.com/reel/")
    notes.append("Instagram lost publish -> container PUBLISHED, matched by caption (1 reel)")
    # --- Instagram: cannot be matched uniquely -> a person decides
    eid = approved("T16 instagram ambiguous")
    fake.ig_lose_publish_response = True
    fake.ig_duplicate_caption = True
    publish(ap, eid, "instagram")
    drain_jobs()
    sleep_backoff()
    drain_jobs()
    p = pub(ap, eid, "instagram")
    fake.ig_duplicate_caption = False
    assert p["state"] == "needs_attention" and p["error_class"] == "ambiguous"
    assert ap.post("/api/publications/%d/retry" % p["id"]).status_code == 409
    assert ap.post("/api/publications/%d/resolve" % p["id"], json={"action": "discard"}).status_code == 403     # only admins resolve
    r = ad.post("/api/publications/%d/resolve" % p["id"], json={"action": "mark_published", "external_url": "https://www.instagram.com/reel/found/"})
    assert r.status_code == 200 and r.json()["state"] == "published"
    notes.append("Instagram ambiguous -> needs_attention -> admin confirmed URL")
    # --- X: tweet created, response lost -> never retried blindly
    eid = approved("T16 x lost tweet")
    x0 = len(fake.x_tweets)
    fake.x_lose_tweet_response = True
    publish(ap, eid, "x")
    drain_jobs()
    p = pub(ap, eid, "x")
    assert p["state"] == "needs_attention" and len(fake.x_tweets) == x0 + 1
    assert ad.post("/api/publications/%d/resolve" % p["id"], json={"action": "retry_anyway"}).status_code == 422       # needs explicit confirm
    assert ad.post("/api/publications/%d/resolve" % p["id"], json={"action": "retry_anyway", "confirm": True}).status_code == 200
    drain_jobs()
    p = pub(ap, eid, "x")
    assert p["state"] == "needs_attention" and len(fake.x_tweets) == x0 + 1       # platform refused the duplicate; still ONE post
    assert ad.post("/api/publications/%d/resolve" % p["id"], json={"action": "mark_published", "external_url": "https://x.com/i/status/%s" % fake.x_tweets[-1]["id"]}).status_code == 200
    notes.append("X lost tweet -> needs_attention; forced retry hit the platform duplicate guard; still 1 post")
    # --- concurrent requests for the same export+account
    eid = approved("T16 concurrent requests")
    v0 = len(fake.videos)
    out = []
    def go():
        out.append(publish(client("appr"), eid, "youtube"))
    ths = [threading.Thread(target=go) for _ in range(5)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert all(r.status_code == 201 for r in out)
    dedup = sum(1 for r in out if r.json()["items"][0].get("deduplicated"))
    with db.conn() as c:
        n_pub = c.execute("SELECT count(*) AS n FROM publications WHERE export_id=%s", (eid,)).fetchone()["n"]
        n_job = c.execute("SELECT count(*) AS n FROM jobs WHERE type='publish' AND payload->>'publication_id' IN (SELECT id::text FROM publications WHERE export_id=%s)", (eid,)).fetchone()["n"]
    assert n_pub == 1 and n_job == 1 and dedup == 4
    drain_jobs()
    assert len(fake.videos) == v0 + 1
    # --- asking again after it was published is a no-op; only an admin who confirms the post is gone can re-post
    again = publish(ap, eid, "youtube").json()["items"][0]
    assert again["deduplicated"] is True and again["state"] == "published" and len(fake.videos) == v0 + 1
    pid = again["id"]
    assert ad.post("/api/publications/%d/resolve" % pid, json={"action": "discard", "note": "deleted on YouTube"}).status_code == 200
    r = publish(ap, eid, "youtube")
    assert r.status_code == 201 and r.json()["items"][0]["id"] != pid
    drain_jobs()
    assert len(fake.videos) == v0 + 2
    notes.append("5 concurrent requests -> 1 publication, 1 job, 1 video; repeat request = no-op; re-post only after admin discard")
    acc.actual = " | ".join(notes)


# =================================================================================== quota / switch-off defers
@pytest.mark.acc("P3-03", "Quota, rate limits and a switch-off while queued defer the work instead of failing it", "YouTube quota exhausted; platform switched off while a publication is queued",
                 "publication WAITING with a next-run time, job not charged an attempt; resumes automatically when allowed")
def test_defer(acc, fake):
    ad, ap = client("admin1"), client("appr")
    eid = approved("P3-03 quota")
    fake.yt_quota_exhausted = True
    publish(ap, eid, "youtube")
    drain_jobs()
    p = pub(ap, eid, "youtube")
    assert p["state"] == "waiting" and p["error_class"] == "quota_exceeded" and p["next_run_at"]
    with db.conn() as c:
        j = c.execute("SELECT state, attempts, run_after > now() AS later FROM jobs WHERE id=%s", (p["job_id"],)).fetchone()
    assert j["state"] == "queued" and j["attempts"] == 0 and j["later"] is True
    fake.yt_quota_exhausted = False
    assert ap.post("/api/publications/%d/retry" % p["id"]).json()["result"] == "retrying now"
    v0 = len(fake.videos)
    drain_jobs()
    assert pub(ap, eid, "youtube")["state"] == "published" and len(fake.videos) == v0 + 1
    # switched off after queueing
    eid = approved("P3-03 switched off while queued")
    publish(ap, eid, "youtube")
    ad.put("/api/admin/publishing/platforms/youtube", json={"mode": "off", "config": {}})
    drain_jobs()
    p = pub(ap, eid, "youtube")
    assert p["state"] == "waiting" and p["error_class"] == "disabled" and len(fake.videos) == v0 + 1
    ad.put("/api/admin/publishing/platforms/youtube", json={"mode": "live", "config": {}})
    with db.conn() as c:
        c.execute("UPDATE publishing_platforms SET config = '{\"_poll_sleep\": 0, \"_poll_tries\": 6, \"_chunk_mb\": 0}' WHERE platform='youtube'")
        c.execute("UPDATE jobs SET run_after=now() WHERE id=%s", (p["job_id"],))
    drain_jobs()
    assert pub(ap, eid, "youtube")["state"] == "published"
    # cancel a queued publication
    eid = approved("P3-03 cancel")
    publish(ap, eid, "youtube")
    pid = pubs(ap, eid)["youtube"]["id"]
    assert ap.post("/api/publications/%d/cancel" % pid).json()["result"] == "cancelled"
    v1 = len(fake.videos)
    drain_jobs()
    assert len(fake.videos) == v1 and ap.get("/api/publications/%d" % pid).json()["state"] == "cancelled"
    acc.actual = "quota -> waiting (job attempts=0, run_after in future) -> published after retry-now; switched off while queued -> waiting/disabled -> published after re-enable; queued cancel sends nothing"


# =================================================================================== secrets
@pytest.mark.acc("P3-04", "Platform credentials are protected", "tokens in the database, API responses and audit log; wrong key; key rotation; no key",
                 "encrypted at rest, never returned or logged, undecryptable with another key, rotation works, storing refused without a key")
def test_secrets(acc, fake, monkeypatch):
    ad = client("admin1")
    with db.conn() as c:
        rows = c.execute("SELECT credentials_enc FROM platform_accounts WHERE credentials_enc IS NOT NULL").fetchall()
    assert rows
    for r in rows:
        blob = bytes(r["credentials_enc"])
        assert not any(t in blob for t in (b"yt-token", b"yt-good", b"fb-token", b"x-token", b"x-refresh", b"access_token"))
    dump = json.dumps([ad.get("/api/admin/publishing/state").json(), ad.get("/api/publications").json(), ad.get("/api/admin/audit?limit=1000").json(),
                       ad.get("/api/publishing/targets").json(), ad.get("/api/admin/status").json()], default=str)
    for tok in ("yt-token", "yt-good", "fb-token", "ig-token", "x-token", "x-refresh", "yt-refresh", "dead-refresh", "yt-new"):
        assert tok not in dump, tok
    s = get_settings()
    old = s.token_enc_key
    blob = bytes(rows[0]["credentials_enc"])
    monkeypatch.setattr(s, "token_enc_key", crypto.new_key())
    with pytest.raises(crypto.CryptoError):
        crypto.decrypt_json(blob)
    newk = crypto.new_key()
    monkeypatch.setattr(s, "token_enc_key", newk + "," + old)               # rotation: new key first, old still readable
    assert crypto.decrypt_json(blob)["access_token"]
    rot = crypto.rotate(blob)
    monkeypatch.setattr(s, "token_enc_key", newk)
    assert crypto.decrypt_json(rot)["access_token"]
    monkeypatch.setattr(s, "token_enc_key", "")
    r = ad.post("/api/admin/publishing/accounts/manual", json={"platform": "x", "label": "nokey", "external_id": "999", "access_token": "secret-token-123"})
    assert r.status_code == 409 and "TOKEN_ENC_KEY" in r.text
    assert ad.post("/api/admin/publishing/oauth/youtube/start").status_code == 409
    monkeypatch.setattr(s, "token_enc_key", old)
    ed = client("ed1")
    for path in ("/api/admin/publishing/state",):
        assert ed.get(path).status_code == 403
    assert ed.put("/api/admin/publishing/global", json={"enabled": True}).status_code == 403
    acc.actual = "ciphertext holds no token text; 0 tokens in 5 API responses + audit log; wrong key -> CryptoError; rotation old->new ok; no key -> storing refused (409)"


# =================================================================================== OAuth connect flows
@pytest.mark.acc("P3-05", "OAuth connect flows (YouTube, X, Facebook/Instagram) with single-use state", "start -> provider redirect -> callback with code; replayed/expired/forged state; Meta page selection",
                 "PKCE + redirect URI correct; code exchanged and stored encrypted; replay/expiry/forgery rejected; Meta selection creates Facebook + Instagram accounts")
def test_oauth(acc, fake):
    ad = client("admin1")
    anon = TestClient(app, follow_redirects=False)
    r = ad.post("/api/admin/publishing/oauth/youtube/start").json()
    q = {k: v[0] for k, v in parse_qs(urlparse(r["url"]).query).items()}
    assert q["client_id"] == "gid" and q["redirect_uri"] == "https://aircast.test/api/admin/publishing/oauth/youtube/callback"
    assert q["code_challenge_method"] == "S256" and q["access_type"] == "offline" and "youtube.upload" in q["scope"] and q["prompt"] == "consent"
    cb = "/api/admin/publishing/oauth/youtube/callback"
    resp = anon.get(cb, params={"code": "good-code", "state": q["state"]})
    assert resp.status_code in (302, 307) and "oauth=ok" in resp.headers["location"]
    assert oauth.load(ACC["youtube"])["access_token"] == "yt-new" and oauth.load(ACC["youtube"])["refresh_token"] == "yt-new-refresh"
    assert "oauth=error" in anon.get(cb, params={"code": "good-code", "state": q["state"]}).headers["location"]                  # replay
    assert "oauth=error" in anon.get(cb, params={"code": "good-code", "state": "forged"}).headers["location"]                     # forged
    r2 = ad.post("/api/admin/publishing/oauth/youtube/start").json()
    st2 = parse_qs(urlparse(r2["url"]).query)["state"][0]
    with db.conn() as c:
        c.execute("UPDATE oauth_states SET expires_at = now() - interval '1 minute' WHERE state=%s", (st2,))
    assert "oauth=error" in anon.get(cb, params={"code": "good-code", "state": st2}).headers["location"]                          # expired
    r3 = ad.post("/api/admin/publishing/oauth/youtube/start").json()
    st3 = parse_qs(urlparse(r3["url"]).query)["state"][0]
    assert "oauth=error" in anon.get(cb, params={"code": "bad-code", "state": st3}).headers["location"]                           # provider refuses code
    assert "oauth=error" in anon.get("/api/admin/publishing/oauth/x/callback", params={"code": "good-code", "state": q["state"]}).headers["location"]
    # X
    rx = ad.post("/api/admin/publishing/oauth/x/start").json()
    qx = {k: v[0] for k, v in parse_qs(urlparse(rx["url"]).query).items()}
    assert "tweet.write" in qx["scope"] and "offline.access" in qx["scope"] and qx["code_challenge_method"] == "S256"
    resp = anon.get("/api/admin/publishing/oauth/x/callback", params={"code": "good-code", "state": qx["state"]})
    assert "oauth=ok" in resp.headers["location"] and oauth.load(ACC["x"])["refresh_token"] == "x-new-refresh"
    # Meta: page selection
    rm = ad.post("/api/admin/publishing/oauth/meta/start").json()
    qm = {k: v[0] for k, v in parse_qs(urlparse(rm["url"]).query).items()}
    assert "instagram_content_publish" in qm["scope"] and "pages_manage_posts" in qm["scope"] and "/v25.0/dialog/oauth" in rm["url"]
    resp = anon.get("/api/admin/publishing/oauth/meta/callback", params={"code": "good-code", "state": qm["state"]})
    loc = resp.headers["location"]
    assert "oauth=select" in loc
    sel_state = parse_qs(urlparse(loc).query)["state"][0]
    pend = ad.get("/api/admin/publishing/oauth/meta/pending/" + sel_state).json()
    assert pend["pages"] == [{"id": "PAGE1", "name": "Test Page", "instagram": "testig"}]
    assert client("ed1").get("/api/admin/publishing/oauth/meta/pending/" + sel_state).status_code == 403
    assert ad.post("/api/admin/publishing/oauth/meta/select", json={"state": sel_state, "page_id": "NOPE"}).status_code == 404
    sel = ad.post("/api/admin/publishing/oauth/meta/select", json={"state": sel_state, "page_id": "PAGE1", "connect_instagram": True})
    assert sel.status_code == 200 and len(sel.json()["accounts"]) == 2
    assert ad.post("/api/admin/publishing/oauth/meta/select", json={"state": sel_state, "page_id": "PAGE1"}).status_code == 404       # single use
    for a in sel.json()["accounts"]:
        assert ad.post("/api/admin/publishing/accounts/%d/test" % a).json()["ok"] is True
    acc.actual = "PKCE S256 + exact redirect URI; code exchange stored encrypted; replay/forged/expired/refused-code all -> error redirect; X + Meta (page select -> Facebook + Instagram accounts) work"
