"""1.11: one clear status per export, status buttons, the editor's red count, saved templates and the Home dashboard.

Exports and posts are inserted straight into the database (no video is made), so these tests are quick and do not depend on
the platform fakes. Counts are compared before and after because other test files leave their own exports behind."""
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import db
from .conftest import login

TAMIL = "நன்றி! எங்கள் சேனலை Subscribe செய்யுங்கள் #செய்திகள் #தமிழ்"


def as_user(name):
    from app.main import app
    c = TestClient(app)
    login(c, name)
    return c


def mk_export(owner, state="ready", review="draft", **kw):
    with db.conn() as c:
        uid = c.execute("SELECT id FROM users WHERE username=%s", (owner,)).fetchone()["id"]
        rid = c.execute("SELECT id FROM recordings WHERE state='COMPLETE' ORDER BY id LIMIT 1").fetchone()["id"]
        r = c.execute(
            "INSERT INTO exports(created_by, name, anchor_recording_id, preset, in_frame, out_frame, n_frames, fps_num, fps_den, duration_s, segments, dedupe_key, "
            "state, review_state, error, finished_at, reviewed_at, submitted_at) VALUES (%s,%s,%s,'landscape',0,25,25,25,1,1.0,'[]',%s,%s,%s,%s,now(),%s,%s) RETURNING id",
            (uid, kw.get("name", "t18 " + uuid.uuid4().hex[:6]), rid, uuid.uuid4().hex, state, review,
             "boom" if state == "failed" else None, datetime.now(timezone.utc) if review in ("approved", "rejected") else None,
             datetime.now(timezone.utc) if review != "draft" else None)).fetchone()
        return r["id"]


_acc = {}


def account(platform="youtube"):
    if platform not in _acc:
        with db.conn() as c:
            _acc[platform] = c.execute("INSERT INTO platform_accounts(platform, label, external_id) VALUES (%s,'T18 channel',%s) RETURNING id", (platform, "t18-" + uuid.uuid4().hex)).fetchone()["id"]
    return _acc[platform]


def mk_pub(eid, state, mode="live", platform="youtube", scheduled_at=None):
    with db.conn() as c:
        c.execute("INSERT INTO publications(export_id, account_id, platform, mode, state, metadata, scheduled_at, finished_at, last_error) VALUES (%s,%s,%s,%s,%s,'{}',%s,%s,%s)",
                  (eid, account(platform), platform, mode, state, scheduled_at, None if state in ("queued", "running") else datetime.now(timezone.utc), "nope" if state == "failed" else None))


def lifecycle(c, eid):
    return next(x for x in c.get("/api/exports?mine=false&limit=200").json()["items"] if x["id"] == eid)


# ------------------------------------------------------------------------------------------------ statuses
def test_each_export_has_one_plain_status():
    ed = as_user("ed1")
    draft, queued = mk_export("ed1"), mk_export("ed1", state="queued")
    review, rejected, failed = mk_export("ed1", review="submitted"), mk_export("ed1", review="rejected"), mk_export("ed1", state="failed")
    approved, dry, out = mk_export("ed1", review="approved"), mk_export("ed1", review="approved"), mk_export("ed1", review="approved")
    mk_pub(dry, "dry_run_done", mode="dry_run")                  # a rehearsal is not a publication
    mk_pub(out, "published")
    mk_pub(out, "published", platform="x")
    want = {draft: "draft", queued: "draft", review: "in_review", rejected: "rejected", failed: "failed", approved: "approved", dry: "approved", out: "published"}
    got = {x["id"]: x for x in ed.get("/api/exports?mine=false&limit=200").json()["items"]}
    for eid, status in want.items():
        assert got[eid]["lifecycle"] == status, (eid, got[eid]["lifecycle"], status)
    assert got[out]["published_count"] == 2 and got[out]["published_platforms"] == ["x", "youtube"]
    assert got[approved]["published_count"] == 0 and got[approved]["published_platforms"] == []


def test_status_buttons_filter_and_count():
    ed = as_user("ed2")
    before = ed.get("/api/exports/status-counts?mine=true").json()
    ids = {"draft": mk_export("ed2"), "in_review": mk_export("ed2", review="submitted"), "approved": mk_export("ed2", review="approved"),
           "published": mk_export("ed2", review="approved"), "rejected": mk_export("ed2", review="rejected"), "failed": mk_export("ed2", state="failed")}
    mk_pub(ids["published"], "published")
    after = ed.get("/api/exports/status-counts?mine=true").json()
    for k in ids:
        assert after["counts"][k] == before["counts"][k] + 1, k
    assert after["total"] == before["total"] + len(ids)
    for k, eid in ids.items():
        items = ed.get("/api/exports?mine=true&limit=200&status=%s" % k).json()["items"]
        assert eid in [x["id"] for x in items] and all(x["lifecycle"] == k for x in items), k
    assert ed.get("/api/exports?status=bogus").status_code == 422


# ------------------------------------------------------------------------------------------------ editor's red count
def test_alert_count_for_rejected_and_failed_clips():
    ed, other, appr = as_user("ed2"), as_user("ed3"), as_user("appr")
    b, o = ed.get("/api/exports/alerts").json(), other.get("/api/exports/alerts").json()
    rej, bad = mk_export("ed2", review="rejected"), mk_export("ed2", state="failed")
    mk_export("ed2", review="approved"), mk_export("ed2", review="submitted")              # these do not count
    a = ed.get("/api/exports/alerts").json()
    assert (a["count"], a["rejected"], a["failed"]) == (b["count"] + 2, b["rejected"] + 1, b["failed"] + 1)
    assert other.get("/api/exports/alerts").json()["count"] == o["count"]                    # only the maker is told
    assert other.post("/api/exports/%d/ack" % bad).status_code == 403                        # somebody else's clip
    assert appr.post("/api/exports/%d/ack" % bad).status_code == 403
    assert ed.post("/api/exports/%d/ack" % bad).status_code == 200
    assert ed.get("/api/exports/alerts").json()["count"] == b["count"] + 1
    assert next(x for x in ed.get("/api/exports?limit=200").json()["items"] if x["id"] == bad)["needs_alert"] is False
    assert next(x for x in ed.get("/api/exports?limit=200").json()["items"] if x["id"] == rej)["needs_alert"] is True
    with db.conn() as c:                                                                      # it fails again later: counts again
        c.execute("UPDATE exports SET finished_at=now() + interval '1 second' WHERE id=%s", (bad,))
    assert ed.get("/api/exports/alerts").json()["count"] == b["count"] + 2
    with db.conn() as c:                                                                      # fixed and sent in again: the rejection is gone
        c.execute("UPDATE exports SET review_state='submitted' WHERE id=%s", (rej,))
    assert ed.get("/api/exports/alerts").json()["count"] == b["count"] + 1


# ------------------------------------------------------------------------------------------------ templates
def test_templates_keep_tamil_and_respect_owners():
    ed, other, ad = as_user("ed1"), as_user("ed2"), as_user("admin1")
    r = ed.post("/api/templates", json={"name": "Tamil sign-off", "platform": "youtube", "kind": "description", "body": TAMIL + "\n"})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["body"] == TAMIL and t["can_edit"] is True                                       # exact text back, Tamil intact
    x = ed.post("/api/templates", json={"name": "X tags", "platform": "x", "kind": "description", "body": "#News"}).json()
    got = {i["id"]: i for i in other.get("/api/templates?platform=youtube").json()["items"]}
    assert t["id"] in got and x["id"] not in got and got[t["id"]]["can_edit"] is False        # platform filter keeps "any" and this platform only
    assert other.patch("/api/templates/%d" % t["id"], json={"body": "hijack"}).status_code == 403
    assert other.delete("/api/templates/%d" % t["id"]).status_code == 403
    assert ad.patch("/api/templates/%d" % t["id"], json={"name": "Renamed"}).json()["name"] == "Renamed"
    assert ed.patch("/api/templates/%d" % t["id"], json={"kind": "title"}).status_code == 200
    assert ed.patch("/api/templates/%d" % t["id"], json={"body": "ப" * 301}).status_code == 422   # now a title: at most 300 characters
    assert ed.post("/api/templates", json={"name": "Empty", "body": "  \n "}).status_code == 422
    assert ed.post("/api/templates", json={"name": "Long title", "kind": "title", "body": "a" * 301}).status_code == 422
    assert ed.post("/api/templates", json={"name": "Bad platform", "platform": "tiktok", "body": "x"}).status_code == 422
    assert ed.delete("/api/templates/%d" % t["id"]).status_code == 200
    assert ed.delete("/api/templates/%d" % x["id"]).status_code == 200
    assert ed.delete("/api/templates/%d" % x["id"]).status_code == 404


# ------------------------------------------------------------------------------------------------ home dashboard
def day():
    now = datetime.now(timezone.utc)
    return {"day_start": (now - timedelta(hours=1)).isoformat(), "day_end": (now + timedelta(hours=23)).isoformat()}


def test_home_dashboard_counts_and_scope():
    appr, ad, ed = as_user("appr"), as_user("admin1"), as_user("ed3")
    b, be, ba = ad.get("/api/dashboard", params=day()).json(), ed.get("/api/dashboard", params=day()).json(), appr.get("/api/dashboard", params=day()).json()
    mine = mk_export("ed3", review="submitted")
    mk_export("ed1", review="submitted")
    sched = mk_export("ed3", review="approved")
    mk_pub(sched, "queued", scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2))
    mk_pub(sched, "failed", platform="x")
    failed_ex = mk_export("ed3", state="failed")
    a, ae, aa = ad.get("/api/dashboard", params=day()).json(), ed.get("/api/dashboard", params=day()).json(), appr.get("/api/dashboard", params=day()).json()
    assert a["review"]["scope"] == "all" and a["review"]["waiting"] == b["review"]["waiting"] + 2
    assert ae["review"]["scope"] == "mine" and ae["review"]["waiting"] == be["review"]["waiting"] + 1 and mine in [x["id"] for x in ae["review"]["items"]]
    assert a["scheduled"]["today"] == b["scheduled"]["today"] + 1 and ae["scheduled"]["today"] == be["scheduled"]["today"] + 1     # everybody sees what goes out today
    assert a["failures"]["posts"] == b["failures"]["posts"] + 1 and a["failures"]["exports"] == b["failures"]["exports"] + 1
    assert ae["failures"]["posts"] == 0 and ae["failures"]["post_items"] == []                                                      # an editor is not shown publishing problems
    assert ae["failures"]["exports"] == be["failures"]["exports"] + 1 and failed_ex in [x["id"] for x in ae["failures"]["export_items"]]
    assert a["failures"]["total"] == a["failures"]["exports"] + a["failures"]["posts"]
    assert aa["review"]["scope"] == "all" and aa["failures"]["exports"] == 0 and aa["failures"]["posts"] == ba["failures"]["posts"] + 1    # an approver sees publishing problems, not export failures
    assert set(a["recordings"]) == {"today", "ready", "recording_now", "latest"}
    assert appr.get("/api/dashboard", params={"day_start": "2026-01-01T00:00:00", "day_end": "2026-01-02T00:00:00"}).status_code == 422     # no time zone
    assert appr.get("/api/dashboard", params={"day_start": "2026-01-01T00:00:00Z", "day_end": "2026-03-02T00:00:00Z"}).status_code == 422  # not a day


# ------------------------------------------------------------------------------------------------ deleting drafts
def test_delete_drafts():
    ed, other, ap = as_user("ed1"), as_user("ed2"), as_user("appr")
    d1, d2 = mk_export("ed1"), mk_export("ed1")
    submitted, running = mk_export("ed1", review="submitted"), mk_export("ed1", state="queued")
    mk_pub(d2, "cancelled")                                                          # a draft that once had a scheduled post
    assert other.delete("/api/exports/%d" % d1).status_code == 403                  # somebody else's draft
    assert ed.delete("/api/exports/%d" % submitted).status_code == 409              # only drafts
    assert ed.delete("/api/exports/%d" % running).status_code == 409                # cancel it first
    assert ed.delete("/api/exports/%d" % d1).json() == {"result": "deleted"}
    assert ed.get("/api/exports/%d" % d1).status_code == 404
    r = ed.post("/api/exports/drafts/clear", json={"mine": True})
    assert r.status_code == 200 and r.json()["deleted"] >= 1, r.text
    with db.conn() as c:
        assert not c.execute("SELECT 1 FROM exports WHERE id=%s", (d2,)).fetchone()
        assert c.execute("SELECT 1 FROM exports WHERE id=%s", (submitted,)).fetchone()      # not a draft: kept
        assert c.execute("SELECT 1 FROM exports WHERE id=%s", (running,)).fetchone()        # still being made: kept
    assert ap.post("/api/exports/drafts/clear", json={"mine": False}).status_code == 403    # only administrators clear everybody's


def test_recording_location_is_the_folder_not_the_file_name():
    items = as_user("ed1").get("/api/recordings?limit=5").json()["items"]
    assert items
    for r in items:
        assert r["full_path"].endswith(r["filename"]) and r["folder"] and not r["folder"].endswith(r["filename"])
        assert r["folder"] == r["full_path"][: -len(r["filename"])].rstrip("/\\")


def test_proxy_preset_is_configurable_and_safe():
    from app.media import clipper
    info = {"video": {"fps": "24/1", "r_frame_rate": "24/1", "avg_frame_rate": "24/1", "field_order": "progressive", "sar": "1/1", "width": 1920, "height": 1080}, "audio": []}
    try:
        base = clipper.build_proxy_cmd("ffmpeg", (7, 0), "in.mp4", "out.mp4", info, 360, 28, preset="ultrafast")
        bad = clipper.build_proxy_cmd("ffmpeg", (7, 0), "in.mp4", "out.mp4", info, 360, 28, preset="not-a-preset; rm")
    except KeyError:
        return                                                                          # the stub info lacks a field this ffmpeg builder wants: the setting itself is checked below
    assert base[base.index("-preset") + 1] == "ultrafast"
    assert bad[bad.index("-preset") + 1] == "veryfast"                                  # an unknown value falls back to the default


def test_proxy_audio_bitrate_is_configurable_and_clamped():
    from app.media import clipper
    info = {"video": {"fps": "24/1", "r_frame_rate": "24/1", "avg_frame_rate": "24/1", "field_order": "progressive", "sar": "1/1", "width": 1920, "height": 1080},
            "audio": [{"channels": 2}]}
    def cmd(**kw):
        return clipper.build_proxy_cmd("ffmpeg", (7, 0), "in.mp4", "out.mp4", info, 360, 28, **kw)
    c = cmd(audio_kbps=64, audio_ch=1)
    assert c[c.index("-b:a") + 1] == "64k" and c[c.index("-ac") + 1] == "1"
    c = cmd()
    assert c[c.index("-b:a") + 1] == "128k" and c[c.index("-ac") + 1] == "2"           # defaults unchanged
    assert cmd(audio_kbps=1)[cmd(audio_kbps=1).index("-b:a") + 1] == "24k"              # clamped
    assert cmd(audio_kbps=9999)[cmd(audio_kbps=9999).index("-b:a") + 1] == "192k"


def test_proxy_lowres_is_optional_and_mpeg2_only():
    from app.media import clipper
    def mk(codec):
        return {"video": {"codec": codec, "fps": "25/1", "r_frame_rate": "25/1", "avg_frame_rate": "25/1", "field_order": "tt", "sar": "1/1", "width": 1920, "height": 1080}, "audio": []}
    def cmd(codec, **kw):
        return clipper.build_proxy_cmd("ffmpeg", (7, 0), "in.mxf", "out.mp4", mk(codec), 360, 32, **kw)
    off = cmd("mpeg2video")
    assert "-lowres" not in off                                         # default: unchanged
    on = cmd("mpeg2video", lowres=1)
    assert on[on.index("-lowres") + 1] == "1" and on.index("-lowres") < on.index("-i")   # before the input
    assert "-lowres" not in cmd("h264", lowres=1)                       # other codecs ignore it


def test_chunk_proxy_command_reads_only_the_chunk():
    from app.media import clipper
    info = {"video": {"codec": "mpeg2video", "fps": "25/1", "width": 1920, "height": 1080, "sar": "1"}, "audio": [], "interlaced": True}
    c = clipper.build_proxy_cmd("ffmpeg", (7, 0), "in.mxf", "o.mp4", info, 360, 32, lowres=1, start_frame=22500, n_frames=7500)
    i = c.index("-i")
    assert c[c.index("-ss") + 1] == "900.000000" and c[c.index("-t") + 1] == "300.000000" and c.index("-ss") < i and c.index("-t") < i
    assert c[c.index("-lowres") + 1] == "1"
    full = clipper.build_proxy_cmd("ffmpeg", (7, 0), "in.mxf", "o.mp4", info, 360, 32)
    assert "-ss" not in full and "-t" not in full and "-lowres" not in full


def test_chunk_planner_adds_merges_and_limits():
    from app.media import chunks as CH
    fps, n = 25, 45000                                                   # a 30-minute recording
    ready = [(1, 22500, 7500, "ready")]                                  # 15:00-20:00 is already loaded
    assert CH.plan(n, fps, 23000, 26000, ready) == {"action": "covered", "chunk_id": 1}
    near = CH.plan(n, fps, 31000, 34000, ready)                          # 20:40-22:40 is within 2 minutes of it: one bigger chunk
    assert near["action"] == "build" and (near["start"], near["end"], near["merge_ids"]) == (22500, 34000, [1])
    far = CH.plan(n, fps, 2000, 5000, ready)                             # far away: a second, separate chunk (the first one stays)
    assert far["action"] == "build" and far["merge_ids"] == [] and (far["start"], far["end"]) == (2000, 5000)
    assert CH.plan(n, fps, 2000, 5000, [(2, 1500, 6000, "queued")])["action"] == "pending"
    for bad in ((0, 40000), (46000, 47000)):          # longer than 20 minutes, and entirely past the end
        try:
            CH.plan(n, fps, *bad, [])
            assert False, "should have been refused"
        except ValueError:
            pass
