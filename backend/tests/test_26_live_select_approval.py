"""AIRCAST_LIVE_RECORD_ALL=off (chosen recordings only) and AIRCAST_APPROVED_NEED_DIFFERENT_LOGIN."""
from app import db
from app.config import Settings, get_settings
from app.services_live import ensure_previews
from .conftest import login
from .test_18_workflow import mk_export


def _growing(name):
    with db.conn() as c:
        return c.execute("INSERT INTO recordings(rel_path, filename, series_key, size_bytes, mtime_ns, state, generation, last_change_seen_at) "
                         "SELECT %s, %s, series_key, 10, 0, 'UNSTABLE', 2, now() FROM recordings LIMIT 1 RETURNING id", (name, name)).fetchone()["id"]


def _jobs(rid):
    with db.conn() as c:
        return [r["state"] for r in c.execute("SELECT state FROM jobs WHERE dedupe_key=%s ORDER BY id", ("live:%d" % rid,)).fetchall()]


def test_env_values(monkeypatch):
    monkeypatch.setenv("AIRCAST_LIVE_RECORD_ALL", "off")
    monkeypatch.setenv("AIRCAST_APPROVED_NEED_DIFFERENT_LOGIN", "false")
    s = Settings()
    assert s.live_record_all is False and s.approved_need_different_login is False


def test_only_chosen_recordings_are_captured(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "live_record_all", False)
    monkeypatch.setattr(s, "live_preview_max", 1)
    with db.conn() as c:
        c.execute("DELETE FROM jobs WHERE type='livepreview'")
    a, b = _growing("sel_a.mxf"), _growing("sel_b.mxf")
    try:
        login(client, "ed1")
        ensure_previews()
        assert _jobs(a) == [] and _jobs(b) == []
        body = {"recording_id": a, "in_tc": "10:00:00:00", "out_tc": "10:00:05:00", "preset": "landscape", "instant": True}
        assert client.post("/api/pending-clips", json=body).status_code == 409
        assert client.post("/api/live/%d/start" % a).status_code == 200
        assert client.post("/api/live/%d/start" % b).status_code == 409          # limit reached
        assert _jobs(a) == ["queued"] and _jobs(b) == []
        items = {r["id"]: r for r in client.get("/api/live").json()["items"]}
        assert items[a]["selected"] and not items[b]["selected"]
        assert client.post("/api/live/%d/stop" % a).status_code == 200
        ensure_previews()
        assert _jobs(a) == ["cancelled"]
        monkeypatch.setattr(s, "live_record_all", True)
        assert client.post("/api/live/%d/start" % a).status_code == 409
        ensure_previews()
        assert _jobs(a)[-1] == "queued" or _jobs(b) == ["queued"]
    finally:
        with db.conn() as c:
            c.execute("DELETE FROM jobs WHERE type='livepreview'")
            c.execute("DELETE FROM recordings WHERE id IN (%s,%s)", (a, b))


def test_own_clip_approval_follows_the_setting(client, monkeypatch):
    s = get_settings()
    eid = mk_export("ed1", review="submitted")
    with db.conn() as c:
        c.execute("UPDATE exports SET submitted_by=created_by WHERE id=%s", (eid,))
    login(client, "ed1")
    assert client.post("/api/exports/%d/approve" % eid, json={}).status_code == 403
    monkeypatch.setattr(s, "approved_need_different_login", False)
    assert client.get("/api/auth/me").json()["user"]["approve_own"] is True
    login(client, "ed2")                                      # another editor still cannot
    assert client.post("/api/exports/%d/approve" % eid, json={}).status_code == 403
    login(client, "ed1")
    r = client.post("/api/exports/%d/approve" % eid, json={})
    assert r.status_code == 200, r.text
    assert r.json()["review_state"] == "approved"
