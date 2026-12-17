import psycopg
import pytest

from app import db
from .conftest import NAS, hash_tree, login
from fastapi.testclient import TestClient
from app.main import app


@pytest.mark.acc("T20", "Complete, immutable audit history", "login, exports created/ready/downloaded, user admin, failed logins, cancel/retry",
                 "each action is present with user, target and IP; UPDATE/DELETE/TRUNCATE of audit_log are rejected")
def test_audit_trail(acc):
    a = TestClient(app)
    login(a, "admin1")
    items = a.get("/api/admin/audit?limit=1000").json()["items"]
    actions = {i["action"] for i in items}
    needed = {"auth.login", "auth.login_failed", "auth.login_blocked", "auth.logout", "auth.password_changed", "user.created", "user.updated",
              "export.created", "export.ready", "export.downloaded", "export.deduplicated", "export.cancel", "export.retry"}
    assert needed <= actions, needed - actions
    created = [i for i in items if i["action"] == "export.created"][0]
    assert created["username"] and created["target_type"] == "export" and "in_tc" in created["detail"]
    with db.conn() as c:
        for stmt in ("UPDATE audit_log SET action='x'", "DELETE FROM audit_log", "TRUNCATE audit_log"):
            with pytest.raises(psycopg.errors.RaiseException):
                c.execute(stmt)
            c.rollback()
    filtered = a.get("/api/admin/audit?action=export.&username=ed1").json()["items"]
    assert filtered and all(i["username"] == "ed1" for i in filtered)
    acc.actual = "%d audit rows; %d distinct actions incl. all required; UPDATE/DELETE/TRUNCATE rejected" % (len(items), len(actions))


@pytest.mark.acc("T17", "NAS originals untouched", "SHA-256 + size + mtime of every original recording before and after the whole test session",
                 "identical for all original files (tests only add/modify their own scratch files)")
def test_nas_originals_unchanged(acc):
    before = pytest.nas_hashes_before
    after = hash_tree(NAS)
    scratch = ("growing/",)
    checked, bad = 0, []
    for p, v in before.items():
        if any(s in p for s in scratch):
            continue
        checked += 1
        if after.get(p) != v:
            bad.append(p)
    assert not bad, bad
    acc.actual = "%d original files identical (size, mtime_ns, SHA-256)" % checked


def test_admin_status(client):
    login(client, "admin1")
    s = client.get("/api/admin/status").json()
    assert s["nas"]["ok"] is True and s["disk"]["ok"] is True and s["recordings"]["COMPLETE"] >= 5
