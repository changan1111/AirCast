"""Offline signed licence: what is accepted, what is refused, and what a lapsed licence does (and never does)."""
import base64
import json
import uuid
from datetime import date, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import db, license as L
from app.main import app
from .conftest import login, rec_id

TODAY = date.today()


def _keypair():
    k = Ed25519PrivateKey.generate()
    e = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
    return e(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())), \
        e(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


PRIV, PUB = _keypair()
OTHER_PRIV, _ = _keypair()


@pytest.fixture
def lic(monkeypatch):
    """Licensing switched ON with our test key; the installation is put back to 'no licence, clock normal' afterwards."""
    monkeypatch.setattr(L, "public_key_b64", lambda: PUB)
    yield
    with db.conn() as c:
        c.execute("UPDATE license_state SET licence=NULL, installed_at=NULL, installed_by=NULL, last_seen=current_date WHERE id=1")


def client(user):
    c = TestClient(app)
    login(c, user)
    return c


def make(expires_in=365, issued_ago=0, key=PRIV, **kw):
    p = {"licence_id": str(uuid.uuid4()), "customer": "Acme TV", "kind": "paid", "issued": (TODAY - timedelta(days=issued_ago)).isoformat(),
         "expires": (TODAY + timedelta(days=expires_in)).isoformat(), "grace_days": 14, "on_expiry": "restrict"}
    p.update(kw)
    return L.encode(p, key)


def install(admin, text):
    return admin.put("/api/admin/license", json={"licence": text})


def state(c=None):
    return (c or client("admin1")).get("/api/admin/license").json()


def export_body():
    a = rec_id("chunk_a.mxf")
    t = client("ed1").get("/api/recordings/%d/timeline" % a).json()["start"]
    return dict(anchor_recording_id=a, in_frame=t + 5, out_frame=t + 40, preset="landscape")


def blocked_calls():
    """The four actions a lapsed licence switches off. Each must answer 403 license_required."""
    ed = client("ed1")
    a = rec_id("chunk_a.mxf")
    return {"export": ed.post("/api/exports", json=export_body()),
            "pending": ed.post("/api/pending-clips", json=dict(recording_id=a, in_tc="10:00:00:10", out_tc="10:00:05:00", preset="landscape")),
            "instant": ed.post("/api/live/%d/clips" % a, json=dict(in_tc="10:00:00:10", out_tc="10:00:05:00", preset="landscape")),
            "publish": client("admin1").post("/api/exports/1/publish", json={"targets": [{"account_id": 1}]})}


def all_blocked(calls):
    return all(r.status_code == 403 and (r.json()["detail"].get("code") if isinstance(r.json().get("detail"), dict) else None) == "license_required" for r in calls.values())


def none_blocked(calls):
    return not any(r.status_code == 403 and "license_required" in r.text for r in calls.values())


# ------------------------------------------------------------------ not switched on: nothing changes
def test_without_a_public_key_nothing_is_enforced():
    assert L.public_key_b64() == ""                                    # the shipped build has no key until the vendor adds theirs
    st = state()
    assert st["enforced"] is False and st["state"] == "not_configured" and st["blocking"] is False
    assert client("ed1").get("/api/license").json()["state"] == "not_configured"
    assert none_blocked(blocked_calls())


# ------------------------------------------------------------------ the file itself
def test_valid_licence_installs_and_shows_who_and_until_when(lic):
    admin = client("admin1")
    assert state(admin)["state"] == "unlicensed" and state(admin)["blocking"] and "Install ID" in state(admin)["message"]
    r = install(admin, make(expires_in=200, max_users=50, note="annual"))
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["state"] == "valid" and st["customer"] == "Acme TV" and st["days_left"] == 200 and st["blocking"] is False and st["max_users"] == 50
    assert none_blocked(blocked_calls())
    s = client("ed1").get("/api/license")                              # every signed-in user gets the banner data, not the internals
    assert s.status_code == 200 and "install_id" not in s.json() and s.json()["state"] == "valid"
    assert client("ed1").get("/api/admin/license").status_code == 403 and client("ed1").put("/api/admin/license", json={"licence": make()}).status_code == 403
    assert "license.installed" in {x["action"] for x in admin.get("/api/admin/audit?limit=100").json()["items"]}


def test_changed_or_foreign_or_junk_files_are_refused_and_store_nothing(lic):
    admin = client("admin1")
    good = json.loads(make(expires_in=30))
    body = base64.urlsafe_b64decode(good["payload"] + "==")
    longer = json.loads(body.replace(TODAY.__add__(timedelta(days=30)).isoformat().encode(), (TODAY + timedelta(days=3650)).isoformat().encode()))
    forged = dict(good, payload=base64.urlsafe_b64encode(json.dumps(longer, separators=(",", ":"), sort_keys=True).encode()).decode().rstrip("="))
    for label, text in {"extended expiry by editing": json.dumps(forged), "signed with someone else's key": make(key=OTHER_PRIV),
                        "not a licence": "hello this is just text, not a licence file at all", "empty fields": json.dumps({"aircast_licence": 1, "payload": "", "signature": ""})}.items():
        r = install(admin, text)
        assert r.status_code == 422 and "Licence not accepted" in r.text, (label, r.text)
    assert state(admin)["state"] == "unlicensed"                        # nothing was stored


def test_a_stored_licence_that_no_longer_verifies_is_invalid(lic):
    install(client("admin1"), make())
    with db.conn() as c:                                               # database edited by hand
        t = c.execute("SELECT licence FROM license_state").fetchone()["licence"]
        c.execute("UPDATE license_state SET licence=%s", (t.replace("a", "b", 1) if '"a' not in t else t[:-5] + "XXXX}",))
    assert state()["state"] == "invalid" and state()["blocking"]


# ------------------------------------------------------------------ expiry
def test_expiring_then_grace_keep_everything_working_with_warnings(lic):
    admin = client("admin1")
    st = install(admin, make(expires_in=10)).json()
    assert st["state"] == "expiring" and st["days_left"] == 10 and not st["blocking"] and "expires in 10 days" in st["message"]
    st = install(admin, make(expires_in=-3, issued_ago=300, grace_days=14)).json()
    assert st["state"] == "grace" and not st["blocking"] and "renew" in st["message"]
    assert none_blocked(blocked_calls())


def test_expired_blocks_only_the_new_work_and_never_the_data(lic):
    admin = client("admin1")
    st = install(admin, make(expires_in=-20, issued_ago=300, grace_days=14)).json()
    assert st["state"] == "expired" and st["blocking"] is True
    assert all_blocked(blocked_calls())
    ed = client("ed1")                                                  # everything else still works
    assert client("appr").get("/api/recordings").status_code == 200 and ed.get("/api/exports").status_code == 200
    assert ed.get("/api/license").json()["state"] == "expired"
    assert admin.get("/api/admin/users").status_code == 200
    # renewing is pasting a new file: no restart, effective at once
    assert install(admin, make(expires_in=90)).json()["state"] == "valid"
    assert none_blocked(blocked_calls())


def test_warn_only_licence_never_blocks(lic):
    st = install(client("admin1"), make(expires_in=-100, issued_ago=400, on_expiry="warn")).json()
    assert st["state"] == "expired" and st["blocking"] is False
    assert none_blocked(blocked_calls())


# ------------------------------------------------------------------ binding, user limit, clock
def test_licence_bound_to_another_installation_or_computer_is_refused(lic):
    admin = client("admin1")
    mine = state(admin)["install_id"]
    assert len(L.norm_id(mine)) == 32
    r = install(admin, make(install_id="0" * 32))                       # a copy made for a different installation (the 'customer 2' case)
    assert r.status_code == 422 and "different installation" in r.text and state(admin)["state"] == "unlicensed"
    assert install(admin, make(install_id=mine)).json()["state"] == "valid"               # the right one, with or without dashes
    assert install(admin, make(install_id=L.norm_id(mine).lower())).status_code == 200
    r = install(admin, make(hardware_id="F" * 32))
    assert r.status_code == 422 and "different computer" in r.text
    assert install(admin, make(install_id=mine, hardware_id=L.hardware_id())).json()["state"] == "valid"


def test_licence_copied_with_the_database_to_another_installation_id_fails(lic):
    """The stored licence is checked every time, so changing the installation (fresh install) invalidates a bound licence."""
    admin = client("admin1")
    install(admin, make(install_id=state(admin)["install_id"]))
    with db.conn() as c:
        old = c.execute("SELECT install_id FROM license_state").fetchone()["install_id"]
        c.execute("UPDATE license_state SET install_id=%s", ("A" * 32,))
    try:
        st = state(admin)
        assert st["state"] == "invalid" and "different installation" in st["message"] and st["blocking"]
        assert all_blocked(blocked_calls())
    finally:
        with db.conn() as c:
            c.execute("UPDATE license_state SET install_id=%s", (old,))


def test_user_limit_applies_to_new_and_reenabled_users_only(lic):
    admin = client("admin1")
    with db.conn() as c:
        n = c.execute("SELECT count(*) AS n FROM users WHERE is_active").fetchone()["n"]
    install(admin, make(max_users=n))
    assert state(admin)["max_users"] == n and state(admin)["users_active"] == n
    r = admin.post("/api/admin/users", json={"username": "overlimit", "display_name": "Over", "role": "approver", "password": "Sup3rStrongPassw0rd!"})
    assert r.status_code == 409 and "allows %d active users" % n in r.text
    assert client("ed1").get("/api/recordings").status_code == 200       # existing users are never removed
    install(admin, make(max_users=n + 1))
    assert admin.post("/api/admin/users", json={"username": "withinlimit", "display_name": "Within", "role": "approver", "password": "Sup3rStrongPassw0rd!"}).status_code == 201
    uid = [u for u in admin.get("/api/admin/users").json()["items"] if u["username"] == "withinlimit"][0]["id"]
    assert admin.patch("/api/admin/users/%d" % uid, json={"is_active": False}).status_code == 200


def test_setting_the_clock_back_does_not_extend_a_licence(lic, monkeypatch):
    admin = client("admin1")
    install(admin, make(expires_in=5, issued_ago=10))
    assert state(admin)["state"] == "expiring"
    monkeypatch.setattr(L, "_real_today", lambda: TODAY + timedelta(days=40))         # time passes: AirCast sees a day 40 days on
    st = state(admin)
    assert st["state"] == "expired" and st["blocking"] is True
    monkeypatch.setattr(L, "_real_today", lambda: TODAY)                                # ...then someone sets the PC clock back to today
    st = state(admin)
    assert st["state"] != "expiring" and st["state"] != "valid", st                      # still counted from the latest date seen
    assert st["clock_warning"] and "earlier" in st["clock_warning"]
    assert st["days_left"] <= -30


def test_licence_issued_in_the_future_is_not_valid_yet(lic):
    st = install(client("admin1"), make(expires_in=400, issued_ago=-20)).json()
    assert st["state"] == "invalid" and "not valid yet" in st["message"] and st["blocking"]
