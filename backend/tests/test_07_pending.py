"""'Clip when finished': a clip requested while a recording is still being written is made from the FINISHED file."""
import threading
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.media import pending as PD
from app.media import timecode as T
from app.services_pending import resolve_waiting
from .conftest import drain_jobs, login, rec_id, wait_export

F = Fraction(25)


def client(user):
    c = TestClient(app)
    login(c, user)
    return c


def tl(c, rid):
    return c.get("/api/recordings/%d/timeline" % rid).json()


class Growing:
    """Make a finished recording look like it is still being written, and put it back afterwards."""
    def __init__(self, filename="chunk_a.mxf"):
        self.rid = rec_id(filename)

    def __enter__(self):
        with db.conn() as c:
            c.execute("UPDATE recordings SET state='UNSTABLE', state_reasons='[\"still growing\"]'::jsonb WHERE id=%s", (self.rid,))
        return self.rid

    def finish(self):
        with db.conn() as c:
            c.execute("UPDATE recordings SET state='COMPLETE', state_reasons='[]'::jsonb WHERE id=%s", (self.rid,))

    def __exit__(self, *a):
        self.finish()


def tcs(rid, i, o, c=None):
    c = c or client("ed1")
    t = tl(c, rid)
    with db.conn() as cc:
        rec = cc.execute("SELECT fps_num, fps_den, tc_drop FROM recordings WHERE id=%s", (rid,)).fetchone()
    fps, drop = Fraction(rec["fps_num"], rec["fps_den"]), bool(rec["tc_drop"])
    return T.frames_to_tc(t["start"] + i, fps, drop), T.frames_to_tc(t["start"] + o, fps, drop), t["start"]


def pend(c, rid, in_tc, out_tc, **kw):
    body = dict(recording_id=rid, in_tc=in_tc, out_tc=out_tc, preset="landscape")
    body.update(kw)
    return c.post("/api/pending-clips", json=body)


def row(pid):
    with db.conn() as c:
        return c.execute("SELECT * FROM pending_clips WHERE id=%s", (pid,)).fetchone()


def n_exports():
    with db.conn() as c:
        return c.execute("SELECT count(*) AS n FROM exports").fetchone()["n"]


# ---------------------------------------------------------------- pure logic
def test_range_inside_one_recording():
    i, o = PD.resolve_range("10:00:00:00", F, False, 25 * 600, "10:01:00:00", "10:01:10:24", False)
    assert i == T.tc_to_frames("10:01:00:00", F, False) and o - i == 25 * 11          # Out is inclusive: 10 s + 24 frames + 1


def test_until_end_means_end_of_this_file():
    i, o = PD.resolve_range("10:00:00:00", F, False, 25 * 600, "10:09:00:00", None, True)
    assert o == T.tc_to_frames("10:00:00:00", F, False) + 25 * 600 and o - i == 25 * 60


def test_recording_that_crosses_midnight():
    start = "23:55:00:00"
    i, o = PD.resolve_range(start, F, False, 25 * 600, "00:02:00:00", "00:03:00:00", False)
    s = T.tc_to_frames(start, F, False)
    assert i - s == 25 * 7 * 60 and o - i == 25 * 60 + 1


@pytest.mark.parametrize("start,in_tc,word", [(None, "10:00:00:00", "start timecode"), ("10:00:00:00", "09:00:00:00", "not inside"),
                                              ("10:00:00:00", "10:20:00:00", "not inside"), ("10:00:00:00", "10:01:00:99", "not valid")])
def test_bad_input_is_refused_with_a_reason(start, in_tc, word):
    with pytest.raises(PD.PendingError) as e:
        PD.resolve_range(start, F, False, 25 * 600, in_tc, "10:30:00:00", False)
    assert word in str(e.value)


# ---------------------------------------------------------------- request validation and permissions
def test_request_validation_and_roles():
    ed = client("ed1")
    a = rec_id("chunk_a.mxf")
    assert pend(ed, a, "10:00:00:00", "10:00:05:00").status_code == 409                                  # already finished: use the editor
    with Growing() as g:
        assert pend(ed, g, "10:00:00:00", None).status_code == 422                                       # no Out and not "until the end"
        assert pend(ed, g, "nonsense", None, until_end=True).status_code == 422
        assert pend(ed, g, "10:00:00:00", "10:00:05:00", preset="square").status_code == 422
        assert pend(ed, 999999, "10:00:00:00", "10:00:05:00").status_code == 404
        assert pend(client("appr"), g, "10:00:00:00", "10:00:05:00").status_code == 403                  # approvers do not make clips


# ---------------------------------------------------------------- the whole life of a waiting clip
def test_waits_then_becomes_the_same_export_the_editor_would_make():
    ed = client("ed1")
    a = rec_id("chunk_a.mxf")
    i_tc, o_tc, start = tcs(a, 20, 69, ed)
    with Growing() as g:
        r = pend(ed, g, i_tc, o_tc, name="waited")
        assert r.status_code == 201, r.text
        pid = r.json()["id"]
        before = n_exports()
        assert resolve_waiting() == 0                                                                     # still growing: nothing is made
        w = row(pid)
        assert w["state"] == "waiting" and "finish" in w["message"].lower() and n_exports() == before
    # the recording is now complete and verified: the next pass makes the export
    assert resolve_waiting() >= 1
    w = row(pid)
    assert w["state"] == "created" and w["export_id"], w
    drain_jobs()
    e = wait_export(ed, w["export_id"])
    assert e["state"] == "ready" and e["validation"]["checks"]["frames"] == 50, e                         # Out is the last frame INCLUDED: 20..69
    # exactly the range the editor would have asked for: the duplicate guard recognises it
    d = ed.post("/api/exports", json=dict(anchor_recording_id=a, in_frame=start + 20, out_frame=start + 70, preset="landscape"))
    assert d.status_code == 201 and d.json().get("deduplicated") and d.json()["id"] == w["export_id"], d.text
    acts = {x["action"] for x in client("admin1").get("/api/admin/audit?limit=200").json()["items"]}
    assert {"pending.requested", "pending.created"} <= acts
    assert resolve_waiting() == 0 and n_exports() == before + 1                                           # never made twice


def test_cancel_rules():
    ed1, ed2, adm = client("ed1"), client("ed2"), client("admin1")
    i_tc, o_tc, _ = tcs(rec_id("chunk_a.mxf"), 5, 30, ed1)
    with Growing() as g:
        p1 = pend(ed1, g, i_tc, o_tc).json()["id"]
        p2 = pend(ed1, g, i_tc, o_tc).json()["id"]
        assert ed2.post("/api/pending-clips/%d/cancel" % p1).status_code == 403                           # not yours
        assert ed1.post("/api/pending-clips/%d/cancel" % p1).status_code == 200
        assert ed1.post("/api/pending-clips/%d/cancel" % p1).status_code == 409                           # already cancelled
        assert adm.post("/api/pending-clips/%d/cancel" % p2).status_code == 200                           # an administrator may
        assert {x["id"] for x in ed2.get("/api/pending-clips").json()["items"]} .isdisjoint({p1, p2})     # others' requests are not listed by default
    before = n_exports()
    assert resolve_waiting() == 0 and n_exports() == before and row(p1)["state"] == "cancelled"           # cancelled clips are never made


def test_failures_say_why_and_never_make_an_export():
    ed = client("ed1")
    a = rec_id("chunk_a.mxf")
    before = n_exports()
    t_old, t_gone = tcs(a, 3, 9, ed)[:2], tcs(a, 4, 9, ed)[:2]          # the timeline is not served while a recording is growing
    with Growing() as g:
        late = pend(ed, g, "00:00:01:00", "00:00:05:00").json()["id"]                                      # an In far outside this recording
        old = pend(ed, g, *t_old).json()["id"]
        gone = pend(ed, g, *t_gone).json()["id"]
        with db.conn() as c:
            c.execute("UPDATE pending_clips SET created_at=now() - interval '30 days' WHERE id=%s", (old,))
            uid = c.execute("SELECT id FROM users WHERE username='ed3'").fetchone()["id"]
            c.execute("UPDATE pending_clips SET created_by=%s WHERE id=%s", (uid, gone))
            c.execute("UPDATE users SET is_active=false WHERE id=%s", (uid,))
    try:
        resolve_waiting()                                                                                   # the recording is finished again
        assert row(late)["state"] == "failed" and "not inside" in row(late)["message"]
        assert row(old)["state"] == "failed" and "Gave up" in row(old)["message"]
        assert row(gone)["state"] == "failed" and "no longer active" in row(gone)["message"]
        assert n_exports() == before
    finally:
        with db.conn() as c:
            c.execute("UPDATE users SET is_active=true WHERE username='ed3'")


def test_two_passes_at_once_make_one_export():
    ed = client("ed1")
    i_tc, o_tc, _ = tcs(rec_id("chunk_a.mxf"), 30, 59, ed)
    with Growing() as g:
        pid = pend(ed, g, i_tc, o_tc).json()["id"]
    before = n_exports()
    out = []
    ts = [threading.Thread(target=lambda: out.append(resolve_waiting())) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    w = row(pid)
    assert w["state"] == "created" and n_exports() == before + 1, (w, out)
    with db.conn() as c:
        n = c.execute("SELECT count(*) AS n FROM audit_log WHERE action='pending.created' AND target_id=%s", (str(pid),)).fetchone()["n"]
    assert n == 1                                                                                           # logged once, not once per pass
    drain_jobs()
