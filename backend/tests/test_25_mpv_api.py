"""In/Out marks from mpv through the API: tokens, sending, replacing, refusing, and equality with pieces added in the editor."""
import shutil

import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import get_settings
from app.main import app
from app.routers import mpv as mpv_router
from .conftest import NAS, login, rec_id
from .test_03_export import timeline

FPS = 25.0


def ed(user="ed1"):
    c = TestClient(app)
    login(c, user)
    return c


def new_token(c, label="pc"):
    r = c.post("/api/mpv/tokens", json={"label": label})
    assert r.status_code == 201, r.text
    return r.json()["token"], r.json()["id"]


def bearer(tok):
    return {"Authorization": "Bearer " + tok}


def tm(frame):
    return frame / FPS


def pc(first, last):
    """A piece as the mpv script sends it: time of the first included frame, time of the LAST included frame."""
    return {"in_time": tm(first), "out_time": tm(last)}


def send(tok, path, pieces, fps=FPS):
    return TestClient(app).post("/api/mpv/pieces", json={"path": path, "fps": fps, "pieces": pieces}, headers=bearer(tok))


def path_of(filename):
    with db.conn() as c:
        return str(NAS / c.execute("SELECT rel_path FROM recordings WHERE filename=%s", (filename,)).fetchone()["rel_path"])


@pytest.fixture
def tok():
    c = ed("ed1")
    t, tid = new_token(c)
    yield t
    c.delete("/api/mpv/tokens/%d" % tid)
    with db.conn() as cc:
        cc.execute("DELETE FROM recording_pieces")


# ---------------------------------------------------------------- tokens
def test_token_is_shown_once_stored_hashed_and_can_be_revoked():
    c = ed()
    t, tid = new_token(c, "newsroom pc")
    assert t.startswith("acm_") and len(t) > 30
    listed = c.get("/api/mpv/tokens").json()["items"]
    assert any(x["id"] == tid and x["label"] == "newsroom pc" for x in listed) and t not in str(listed)     # never shown again
    with db.conn() as cc:
        row = cc.execute("SELECT token_hash FROM api_tokens WHERE id=%s", (tid,)).fetchone()
    assert row["token_hash"] != t and len(row["token_hash"]) == 64 and t not in str(row)                  # only the SHA-256 hash is kept
    assert send(t, path_of("chunk_a.mxf"), []).status_code == 200
    assert c.delete("/api/mpv/tokens/%d" % tid).status_code == 200
    r = send(t, path_of("chunk_a.mxf"), [])
    assert r.status_code == 401 and "revoked" in r.text
    assert c.delete("/api/mpv/tokens/%d" % tid).status_code == 404                                           # already revoked


def test_token_rules_scope_roles_cookies_and_other_users():
    c1, c2 = ed("ed1"), ed("ed2")
    t, tid = new_token(c1)
    assert c2.delete("/api/mpv/tokens/%d" % tid).status_code == 404                                          # not someone else's
    assert all(x["id"] != tid for x in c2.get("/api/mpv/tokens").json()["items"])
    assert ed("appr").post("/api/mpv/tokens", json={}).status_code == 403                                      # approvers do not make tokens
    p = path_of("chunk_a.mxf")
    assert TestClient(app).post("/api/mpv/pieces", json={"path": p, "pieces": []}).status_code == 401       # no token
    assert c1.post("/api/mpv/pieces", json={"path": p, "pieces": []}).status_code == 401                     # a logged-in COOKIE is not enough
    assert send("acm_nonsense", p, []).status_code == 401 and send("x", p, []).status_code == 401
    with db.conn() as cc:
        cc.execute("UPDATE api_tokens SET scope='other' WHERE id=%s", (tid,))
    assert send(t, p, []).status_code == 403                                                                 # wrong scope
    with db.conn() as cc:
        cc.execute("UPDATE api_tokens SET scope='marks' WHERE id=%s", (tid,))
    assert send(t, p, []).status_code == 200
    c1.delete("/api/mpv/tokens/%d" % tid)


def test_token_of_a_deactivated_user_stops_working():
    c = ed("ed3")
    t, tid = new_token(c)
    try:
        with db.conn() as cc:
            cc.execute("UPDATE users SET is_active=false WHERE username='ed3'")
        assert send(t, path_of("chunk_a.mxf"), []).status_code == 401
    finally:
        with db.conn() as cc:
            cc.execute("UPDATE users SET is_active=true WHERE username='ed3'")
        ed("ed3").delete("/api/mpv/tokens/%d" % tid)


def test_rate_limit_per_token(tok, monkeypatch):
    monkeypatch.setattr(get_settings(), "mpv_rate_per_minute", 3)
    mpv_router._hits.clear()
    p = path_of("chunk_a.mxf")
    assert [send(tok, p, []).status_code for _ in range(4)] == [200, 200, 200, 429]
    mpv_router._hits.clear()


# ---------------------------------------------------------------- sending and frame numbers
def test_times_become_frames_with_the_exclusive_end(tok):
    a = rec_id("chunk_a.mxf")
    s = timeline(ed(), a)["start"]
    r = send(tok, path_of("chunk_a.mxf"), [pc(10, 19), pc(0, 0), pc(199, 199)])           # chunk_a has 200 frames
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["count"] == 3 and j["recording_id"] == a and j["message"] == "Sent 3 pieces to AirCast"
    got = [(p["in_frame"], p["out_frame"], p["n_frames"]) for p in j["pieces"]]
    assert got == [(s + 10, s + 20, 10), (s, s + 1, 1), (s + 199, s + 200, 1)]               # out_frame = last included frame + 1
    assert [p["file_in_frame"] for p in j["pieces"]] == [10, 0, 199]
    assert j["pieces"][0]["in_tc"] and j["pieces"][0]["out_tc"] and j["pieces"][0]["fps"] == "25/1"
    staged = ed().get("/api/recordings/%d/pieces" % a).json()                                  # what the editor screen reads: the same numbers
    assert [(p["in_frame"], p["out_frame"], p["n_frames"]) for p in staged["items"]] == got
    assert staged["max_pieces"] == get_settings().max_pieces and staged["stale"] == 0


def test_second_chunk_is_placed_after_the_first_on_the_timeline(tok):
    a, b = rec_id("chunk_a.mxf"), rec_id("chunk_b.mxf")
    s = timeline(ed(), a)["start"]
    r = send(tok, path_of("chunk_b.mxf"), [pc(5, 34)])
    assert r.status_code == 200, r.text
    assert (r.json()["pieces"][0]["in_frame"], r.json()["pieces"][0]["out_frame"]) == (s + 200 + 5, s + 200 + 35)


def test_a_new_send_replaces_and_an_empty_send_clears(tok):
    a = rec_id("chunk_a.mxf")
    c = ed()
    p = path_of("chunk_a.mxf")
    assert send(tok, p, [pc(1, 5), pc(10, 15)]).json()["count"] == 2
    assert send(tok, p, [pc(20, 30)]).json()["count"] == 1
    items = c.get("/api/recordings/%d/pieces" % a).json()["items"]
    assert len(items) == 1 and items[0]["file_in_frame"] == 20
    r = send(tok, p, [])
    assert r.status_code == 200 and r.json()["count"] == 0 and "Cleared" in r.json()["message"]
    assert c.get("/api/recordings/%d/pieces" % a).json()["items"] == []
    send(tok, p, [pc(1, 5), pc(10, 15), pc(20, 25)])
    first = c.get("/api/recordings/%d/pieces" % a).json()["items"]
    assert c.delete("/api/recordings/%d/pieces?ids=%d" % (a, first[0]["id"])).json()["cleared"] == 1       # only the ones that were added
    assert [x["file_in_frame"] for x in c.get("/api/recordings/%d/pieces" % a).json()["items"]] == [10, 20]
    assert c.delete("/api/recordings/%d/pieces" % a).json()["cleared"] == 2


def test_pieces_overlap_and_keep_the_order_sent(tok):
    a = rec_id("chunk_a.mxf")
    send(tok, path_of("chunk_a.mxf"), [pc(50, 100), pc(40, 60)])
    items = ed().get("/api/recordings/%d/pieces" % a).json()["items"]
    assert [x["file_in_frame"] for x in items] == [50, 40]


def test_staged_pieces_belong_to_one_editor(tok):
    a = rec_id("chunk_a.mxf")
    send(tok, path_of("chunk_a.mxf"), [pc(1, 5)])
    assert len(ed("ed1").get("/api/recordings/%d/pieces" % a).json()["items"]) == 1
    assert ed("ed2").get("/api/recordings/%d/pieces" % a).json()["items"] == []
    assert ed("ed2").delete("/api/recordings/%d/pieces" % a).json()["cleared"] == 0
    assert len(ed("ed1").get("/api/recordings/%d/pieces" % a).json()["items"]) == 1


def test_a_replaced_file_drops_its_staged_pieces(tok):
    a = rec_id("chunk_a.mxf")
    send(tok, path_of("chunk_a.mxf"), [pc(1, 5)])
    with db.conn() as cc:
        cc.execute("UPDATE recording_pieces SET generation = generation + 5 WHERE recording_id=%s", (a,))
    j = ed().get("/api/recordings/%d/pieces" % a).json()
    assert j["items"] == [] and j["stale"] == 1


# ---------------------------------------------------------------- refusals (plain words, nothing half-saved)
def test_bad_ranges_are_refused_and_the_old_list_is_kept(tok):
    a = rec_id("chunk_a.mxf")
    p = path_of("chunk_a.mxf")
    send(tok, p, [pc(1, 5)])
    r = send(tok, p, [pc(20, 30), {"in_time": tm(40), "out_time": tm(30)}])
    assert r.status_code == 422 and "piece 2" in r.text and "Out is before In" in r.text
    r = send(tok, p, [pc(10, 200)])                                                             # frame 200 does not exist (0..199)
    assert r.status_code == 422 and "past the end" in r.text
    r = send(tok, p, [{"in_time": 1.0}])
    assert r.status_code == 422
    assert [x["file_in_frame"] for x in ed().get("/api/recordings/%d/pieces" % a).json()["items"]] == [1]


def test_fifty_pieces_are_accepted_and_fifty_one_are_not(tok):
    p = path_of("chunk_a.mxf")
    assert send(tok, p, [pc(i, i + 1) for i in range(50)]).json()["count"] == 50
    r = send(tok, p, [pc(i, i + 1) for i in range(51)])
    assert r.status_code == 422 and "too many" in r.text


@pytest.mark.parametrize("bad", ["../etc/passwd", "chunks/../../etc/passwd", "/etc/passwd", "C:\\Windows\\system32\\x.mxf", "", "chunks/\x00chunk_a.mxf"])
def test_path_traversal_and_foreign_paths_are_refused(tok, bad):
    r = send(tok, bad, [pc(1, 5)])
    assert r.status_code in (404, 422), r.text
    with db.conn() as cc:
        assert cc.execute("SELECT count(*) AS n FROM recording_pieces").fetchone()["n"] == 0


def test_relative_and_missing_and_unfinished_files(tok):
    assert send(tok, "chunks/chunk_a.mxf", [pc(1, 5)]).status_code == 200                      # the PC already removed its NAS folder
    r = send(tok, str(NAS / "chunks" / "no_such_file.mxf"), [pc(1, 5)])
    assert r.status_code == 404 and "file not found in AirCast" in r.text
    r = send(tok, path_of("truncated.mxf"), [pc(1, 5)])
    assert r.status_code == 409 and "not finished" in r.text


def test_frame_rate_mismatch_is_reported_and_the_files_rate_is_used(tok):
    r = send(tok, path_of("chunk_a.mxf"), [pc(10, 19)], fps=29.97)
    assert r.status_code == 200 and any("frame rate mismatch" in w for w in r.json()["warnings"])
    assert r.json()["pieces"][0]["n_frames"] == 10


def test_unindexed_file_is_refused_with_the_manual_mode_instruction(tok, monkeypatch):
    extra = NAS / "chunks" / "not_indexed_yet.mxf"
    shutil.copy(NAS / "chunks" / "chunk_a.mxf", extra)
    try:
        monkeypatch.setattr(get_settings(), "index_proxy_mode", "manual")
        r = send(tok, str(extra), [pc(1, 5)])
        assert r.status_code == 409 and "tick it in Recordings" in r.text and "Today's files" in r.text
        monkeypatch.setattr(get_settings(), "index_proxy_mode", "auto")
        r = send(tok, str(extra), [pc(1, 5)])
        assert r.status_code == 409 and "not indexed yet" in r.text
    finally:
        extra.unlink()


def test_refused_file_types_are_not_saved(tok, monkeypatch):
    monkeypatch.setattr(get_settings(), "mpv_refuse_types", "mxf:mpeg2video")
    r = send(tok, path_of("chunk_a.mxf"), [pc(1, 5)])
    assert r.status_code == 422 and "not accepted for this file type" in r.text


def test_every_send_is_in_the_audit_log(tok):
    send(tok, path_of("chunk_a.mxf"), [pc(1, 5)])
    with db.conn() as cc:
        n = cc.execute("SELECT count(*) AS n FROM audit_log WHERE action='mpv.pieces_sent'").fetchone()["n"]
        t = cc.execute("SELECT count(*) AS n FROM audit_log WHERE action='mpv.token_created'").fetchone()["n"]
    assert n >= 1 and t >= 1


# ---------------------------------------------------------------- the point: same frames, same export as pieces added in the editor
def test_mpv_pieces_export_exactly_like_editor_pieces(tok):
    c = ed()
    a, b = rec_id("chunk_a.mxf"), rec_id("chunk_b.mxf")
    s = timeline(c, a)["start"]
    editor = [dict(recording_id=a, in_frame=s + 10, out_frame=s + 60), dict(recording_id=b, in_frame=s + 205, out_frame=s + 235)]
    first = c.post("/api/exports", json=dict(pieces=editor, preset="landscape", name="editor pieces"))
    assert first.status_code == 201, first.text
    send(tok, path_of("chunk_a.mxf"), [pc(10, 59)])                                           # frames 10..59 included
    send(tok, path_of("chunk_b.mxf"), [pc(5, 34)])                                            # frames 5..34 of chunk_b
    staged = [ed().get("/api/recordings/%d/pieces" % r).json()["items"][0] for r in (a, b)]
    from_mpv = [dict(recording_id=p["recording_id"], in_frame=p["in_frame"], out_frame=p["out_frame"]) for p in staged]   # what the editor screen sends
    assert from_mpv == editor
    again = c.post("/api/exports", json=dict(pieces=from_mpv, preset="landscape", name="from mpv"))
    assert again.status_code == 201 and again.json().get("deduplicated") and again.json()["id"] == first.json()["id"], again.text   # the same pieces are the same clip
    c.post("/api/exports/%d/cancel" % first.json()["id"])
