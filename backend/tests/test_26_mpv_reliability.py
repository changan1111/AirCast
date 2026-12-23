"""Reliability of In/Out sends from mpv: simultaneous sends, the wrong-file warning, and numbers that are not numbers."""
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app import db
from app.main import app
from .conftest import NAS, rec_id
from .test_25_mpv_api import bearer, ed, path_of, pc, send, tok  # noqa: F401  (tok is a fixture)


def post_raw(tok_, body_text):
    return TestClient(app).post("/api/mpv/pieces", content=body_text, headers=dict(bearer(tok_), **{"Content-Type": "application/json"}))


def test_simultaneous_sends_all_succeed_and_leave_one_clean_list(tok):
    """A key pressed twice, or two PCs on one token: before the row lock, most of these failed with a server error (database key clash)."""
    path = path_of("chunk_a.mxf")
    pieces = [pc(10, 25), pc(50, 75), pc(100, 125), pc(150, 160)]
    with ThreadPoolExecutor(max_workers=12) as ex:
        codes = list(ex.map(lambda _: send(tok, path, pieces).status_code, range(24)))
    assert codes == [200] * 24, codes
    with db.conn() as c:
        rows = c.execute("SELECT position, file_in_frame, file_out_frame FROM recording_pieces WHERE recording_id=%s ORDER BY position",
                         (rec_id("chunk_a.mxf"),)).fetchall()
    assert [(r["position"], r["file_in_frame"], r["file_out_frame"]) for r in rows] == [(1, 10, 26), (2, 50, 76), (3, 100, 126), (4, 150, 161)]


def test_simultaneous_sends_with_different_lists_end_with_one_of_them(tok):
    path = path_of("chunk_a.mxf")
    lists = [[pc(10, 25)], [pc(20, 30), pc(40, 50)], [pc(60, 70), pc(80, 90), pc(100, 110)]]
    with ThreadPoolExecutor(max_workers=9) as ex:
        codes = list(ex.map(lambda i: send(tok, path, lists[i % 3]).status_code, range(9)))
    assert codes == [200] * 9
    with db.conn() as c:
        n = c.execute("SELECT count(*) AS n FROM recording_pieces WHERE recording_id=%s", (rec_id("chunk_a.mxf"),)).fetchone()["n"]
    assert n in (1, 2, 3)                                   # one complete list, never a mix of two


def test_player_length_that_does_not_match_the_file_is_a_warning(tok):
    body = lambda dur, org: '{"path": "%s", "fps": 25, "duration": %s, "origin": %s, "pieces": [{"in_time": 0.4, "out_time": 1.0}]}' % (path_of("chunk_a.mxf"), dur, org)
    r = post_raw(tok, body(300, 0))
    assert r.status_code == 200 and any("differs" in w and "right file" in w for w in r.json()["warnings"])
    assert post_raw(tok, body(8.0, 0)).json()["warnings"] == []                      # the right file
    assert post_raw(tok, body(3608.0, 3600)).json()["warnings"] == []                # a file whose clock starts at 3600 s: the origin is taken off


def test_numbers_that_are_not_numbers_never_crash_the_server(tok):
    p = path_of("chunk_a.mxf")
    for field in ("duration", "origin", "fps"):
        for bad in ("NaN", "Infinity", "-Infinity"):
            raw = '{"path": "%s", "fps": 25, "pieces": [{"in_time": 0.4, "out_time": 1.0}], "%s": %s}' % (p, field, bad)
            assert post_raw(tok, raw).status_code in (200, 422), (field, bad)
    for bad in ("NaN", "Infinity"):
        raw = '{"path": "%s", "fps": 25, "pieces": [{"in_time": 0.4, "out_time": %s}]}' % (p, bad)
        r = post_raw(tok, raw)
        assert r.status_code == 422 and "not a number" in r.json()["detail"]


def test_the_scripts_version_is_in_the_audit_log_and_the_token_is_not(tok):
    p = path_of("chunk_a.mxf")
    post_raw(tok, '{"path": "%s", "fps": 25, "client": "aircast.lua 1.1 / mpv 0.37.0", "pieces": [{"in_time": 0.4, "out_time": 1.0}]}' % p)
    with db.conn() as c:
        rows = c.execute("SELECT detail FROM audit_log WHERE action='mpv.pieces_sent' ORDER BY id DESC LIMIT 3").fetchall()
    assert "aircast.lua 1.1" in str(rows) and tok not in str(rows)
