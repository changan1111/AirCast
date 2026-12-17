import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.config import get_settings
from .conftest import login, rec_id


def fresh():
    return TestClient(app)


PUBLIC = {"/api/health", "/api/auth/login", "/api/docs", "/api/openapi.json"}


@pytest.mark.acc("T18", "Unauthorized access is refused everywhere", "every API route without a session, wrong roles, missing CSRF",
                 "401 without session; 403 for wrong role / missing CSRF; no data leaked")
def test_unauthorized(acc):
    c = fresh()
    paths = app.openapi()["paths"]
    checked = 0
    for p, methods in paths.items():
        if p in PUBLIC or p.endswith("/callback"):      # OAuth callback: authority comes from the single-use state (tested in test_06)
            continue
        import re
        url = re.sub(r"\{[^}]+\}", "1", p)
        for m in methods:
            r = c.request(m.upper(), url, json={} if m != "get" else None)
            assert r.status_code == 401, (m, p, r.status_code)
            checked += 1
    # wrong role
    ed = fresh()
    login(ed, "ed1")
    for p in ("/api/admin/status", "/api/admin/users", "/api/admin/audit"):
        assert ed.get(p).status_code == 403
    ap = fresh()
    login(ap, "appr")
    assert ap.post("/api/exports", json={"anchor_recording_id": 1, "in_frame": 0, "out_frame": 5, "preset": "landscape"}).status_code == 403
    # CSRF: valid session cookie but no header
    nc = fresh()
    r = nc.post("/api/auth/login", json={"username": "ed1", "password": "Passw0rd-Long-1"})
    assert r.status_code == 200
    r = nc.post("/api/recordings/1/proxy")
    assert r.status_code == 403 and "CSRF" in r.text
    acc.actual = "%d route/method combinations returned 401 unauthenticated; editor 403 on admin; approver 403 on export; missing CSRF 403" % checked


def test_login_cookie_flags_and_wrong_password():
    c = fresh()
    r = c.post("/api/auth/login", json={"username": "ed1", "password": "wrong"})
    assert r.status_code == 401
    r = c.post("/api/auth/login", json={"username": "ed1", "password": "Passw0rd-Long-1"})
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc


def test_login_throttle():
    c = fresh()
    for _ in range(get_settings().login_max_failures):
        assert c.post("/api/auth/login", json={"username": "ed3", "password": "bad"}).status_code == 401
    r = c.post("/api/auth/login", json={"username": "ed3", "password": "Passw0rd-Long-1"})
    assert r.status_code == 429
    with db.conn() as cn:
        cn.execute("DELETE FROM login_attempts")


def test_logout_revokes_session():
    c = fresh()
    login(c, "ed2")
    assert c.get("/api/auth/me").status_code == 200
    assert c.post("/api/auth/logout").status_code == 200
    assert c.get("/api/auth/me").status_code == 401


def test_idle_session_expires():
    c = fresh()
    login(c, "ed2")
    with db.conn() as cn:
        cn.execute("UPDATE sessions SET last_seen_at = now() - interval '2 days' WHERE user_id=(SELECT id FROM users WHERE username='ed2')")
    assert c.get("/api/auth/me").status_code == 401


def test_disabled_user_loses_access():
    a, e = fresh(), fresh()
    login(a, "admin1")
    login(e, "ed3")
    uid = [u["id"] for u in a.get("/api/admin/users").json()["items"] if u["username"] == "ed3"][0]
    assert a.patch("/api/admin/users/%d" % uid, json={"is_active": False}).status_code == 200
    assert e.get("/api/auth/me").status_code == 401
    assert fresh().post("/api/auth/login", json={"username": "ed3", "password": "Passw0rd-Long-1"}).status_code == 401
    assert a.patch("/api/admin/users/%d" % uid, json={"is_active": True}).status_code == 200


def test_admin_cannot_disable_self():
    a = fresh()
    me = login(a, "admin1")["user"]
    assert a.patch("/api/admin/users/%d" % me["id"], json={"is_active": False}).status_code == 409


def test_password_policy_and_change_revokes_other_sessions():
    a = fresh()
    login(a, "admin1")
    r = a.post("/api/admin/users", json={"username": "weak1", "display_name": "x", "password": "short", "role": "editor"})
    assert r.status_code == 422
    assert a.post("/api/admin/users", json={"username": "newed", "display_name": "New", "password": "Str0ng-Password-9", "role": "editor"}).status_code == 201
    s1, s2 = fresh(), fresh()
    login(s1, "newed", "Str0ng-Password-9")
    login(s2, "newed", "Str0ng-Password-9")
    r = s1.post("/api/auth/change-password", json={"current_password": "Str0ng-Password-9", "new_password": "An0ther-Password-9"})
    assert r.status_code == 200
    assert s1.get("/api/auth/me").status_code == 200
    assert s2.get("/api/auth/me").status_code == 401


def test_editor_cannot_cancel_someone_elses_export():
    from app import services_jobs as jobs
    import json
    with db.conn() as cn:
        ed1 = cn.execute("SELECT id FROM users WHERE username='ed1'").fetchone()["id"]
        rid = rec_id("chunk_a.mxf")
        j, _ = jobs.enqueue(cn, "export", {"export_id": 0}, created_by=ed1, dedupe_key="x-sec-test")
    e2 = fresh()
    login(e2, "ed2")
    assert e2.post("/api/jobs/%d/cancel" % j).status_code == 403
    with db.conn() as cn:
        cn.execute("UPDATE jobs SET state='cancelled' WHERE id=%s", (j,))


def test_worker_refuses_paths_outside_nas():
    from app import worker
    with pytest.raises(worker.Fatal):
        worker._source_path("../../etc/passwd")
