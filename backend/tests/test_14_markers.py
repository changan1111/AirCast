"""Live markers: shared notes on moments in a recording. They never cut anything and are never switched off by a lapsed licence."""
import pytest
from fastapi.testclient import TestClient

from app import db, license as L
from app.main import app
from .conftest import login, rec_id
from .test_13_license import PRIV, PUB, make, install


def client(user):
    c = TestClient(app)
    login(c, user)
    return c


def test_add_list_delete_and_rules():
    ed1, ed2, adm, appr = client("ed1"), client("ed2"), client("admin1"), client("appr")
    a = rec_id("chunk_a.mxf")
    assert TestClient(app).get("/api/markers?recording_id=%d" % a).status_code == 401
    r = ed1.post("/api/markers", json={"recording_id": a, "tc": "10:00:12:05", "note": "  goal  "})
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    items = appr.get("/api/markers?recording_id=%d" % a).json()["items"]                    # everyone signed in can read them
    assert any(x["id"] == mid and x["note"] == "goal" and x["tc"] == "10:00:12:05" for x in items)
    assert appr.post("/api/markers", json={"recording_id": a, "tc": "10:00:12:05"}).status_code == 403      # only editors write
    assert ed1.post("/api/markers", json={"recording_id": a, "tc": "bad"}).status_code == 422
    assert ed1.post("/api/markers", json={"recording_id": a, "tc": "10:00:12:05", "note": "x" * 201}).status_code == 422
    assert ed1.post("/api/markers", json={"recording_id": 999999, "tc": "10:00:12:05"}).status_code == 404
    assert ed2.delete("/api/markers/%d" % mid).status_code == 404                              # someone else's marker
    assert ed1.delete("/api/markers/%d" % mid).status_code == 200
    m2 = ed1.post("/api/markers", json={"recording_id": a, "tc": "10:00:20:00", "note": "second"}).json()["id"]
    assert adm.delete("/api/markers/%d" % m2).status_code == 200                               # an administrator may remove any
    assert ed1.delete("/api/markers/%d" % m2).status_code == 404


def test_markers_survive_an_expired_licence(monkeypatch):
    monkeypatch.setattr(L, "public_key_b64", lambda: PUB)
    adm, ed = client("admin1"), client("ed1")
    try:
        assert install(adm, make(expires_in=-60, issued_ago=300, grace_days=7)).json()["blocking"] is True
        a = rec_id("chunk_a.mxf")
        r = ed.post("/api/markers", json={"recording_id": a, "tc": "10:00:30:00", "note": "still works"})
        assert r.status_code == 201, r.text
        assert ed.get("/api/markers?recording_id=%d" % a).status_code == 200
        ed.delete("/api/markers/%d" % r.json()["id"])
    finally:
        with db.conn() as c:
            c.execute("UPDATE license_state SET licence=NULL, installed_at=NULL, installed_by=NULL, last_seen=current_date WHERE id=1")
