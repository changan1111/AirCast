"""Several In/Out pieces joined into one clip, from one recording or several, in the order given."""
import subprocess
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.media import clipper
from app.media import pieces as PC
from app.media.ffrun import ffmpeg_version_major_minor
from .conftest import NAS, WorkerThreads, login, rec_id, wait_export
from .test_03_export import FF, file_md5, ref_md5, rec_info, timeline

F25 = Fraction(25)


def seg(rid, a, n):
    return {"recording_id": rid, "generation": 1, "rel_path": "x%d.mxf" % rid, "local_in": a, "n_frames": n}


def ed():
    c = TestClient(app)
    login(c, "ed1")
    return c


def P(rid, i, o):
    return dict(recording_id=rid, in_frame=i, out_frame=o)


# ---------------------------------------------------------------- pure logic
def test_pieces_are_joined_in_the_order_given():
    segs, total = PC.combine([[seg(2, 100, 50)], [seg(1, 0, 25), seg(2, 0, 10)]], [F25, F25], 20, 10_000)
    assert [(s["recording_id"], s["local_in"]) for s in segs] == [(2, 100), (1, 0), (2, 0)] and total == 85


def test_different_frame_rates_are_refused_with_a_clear_message():
    with pytest.raises(PC.PieceError) as e:
        PC.combine([[seg(1, 0, 25)], [seg(2, 0, 30)]], [F25, Fraction(30000, 1001)], 20, 10_000)
    assert "piece 2" in str(e.value) and "frame rate" in str(e.value)


@pytest.mark.parametrize("plans,fps,mx,mf,word", [([], [], 20, 100, "at least one"), ([[seg(1, 0, 5)]] * 3, [F25] * 3, 2, 100, "too many"),
                                                  ([[seg(1, 0, 500)]], [F25], 20, 100, "longer"), ([[]], [F25], 20, 100, "empty")])
def test_limits(plans, fps, mx, mf, word):
    with pytest.raises(PC.PieceError) as e:
        PC.combine(plans, fps, mx, mf)
    assert word in str(e.value)


def test_single_piece_is_unchanged():
    s = [seg(1, 10, 20)]
    segs, total = PC.combine([s], [F25], 20, 1000)
    assert segs == s and total == 20


# ---------------------------------------------------------------- through the API and the production export path
def test_two_pieces_become_one_validated_clip():
    c = ed()
    a = rec_id("chunk_a.mxf")
    s = timeline(c, a)["start"]
    r = c.post("/api/exports", json=dict(pieces=[P(a, s + 10, s + 60), P(a, s + 100, s + 130)], preset="landscape", name="two pieces"))
    assert r.status_code == 201, r.text
    j = r.json()
    assert len(j["pieces"]) == 2 and j["n_frames"] == 80 and [p["n_frames"] for p in j["pieces"]] == [50, 30]
    with WorkerThreads(2):
        e = wait_export(c, j["id"])
    assert e["state"] == "ready" and e["validation"]["checks"]["frames"] == 80 and not e["validation"]["problems"], e
    again = c.post("/api/exports", json=dict(pieces=[P(a, s + 10, s + 60), P(a, s + 100, s + 130)], preset="landscape"))
    assert again.json().get("deduplicated") and again.json()["id"] == j["id"]                 # the same pieces are the same clip
    swapped = c.post("/api/exports", json=dict(pieces=[P(a, s + 100, s + 130), P(a, s + 10, s + 60)], preset="landscape"))
    assert not swapped.json().get("deduplicated") and swapped.json()["id"] != j["id"]          # a different order is a different clip
    c.post("/api/exports/%d/cancel" % swapped.json()["id"])


def test_pieces_from_two_recordings_out_of_order_are_frame_exact(tmp_path):
    """The segment plan the API stores, run through the production builder losslessly, equals the source frames in piece order."""
    c = ed()
    a, b = rec_id("chunk_a.mxf"), rec_id("chunk_b.mxf")
    t = timeline(c, a)                      # a and b are one continuous run: absolute frames 0..199 = a, 200..399 = b
    s = t["start"]
    r = c.post("/api/exports", json=dict(pieces=[P(b, s + 210, s + 240), P(a, s + 150, s + 165), P(a, s + 0, s + 5)], preset="landscape"))
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    with db.conn() as cc:
        row = cc.execute("SELECT segments, n_frames FROM exports WHERE id=%s", (eid,)).fetchone()
        recs = {x["id"]: x for x in cc.execute("SELECT * FROM recordings WHERE id IN (%s,%s)", (a, b)).fetchall()}
    c.post("/api/exports/%d/cancel" % eid)
    assert row["n_frames"] == 30 + 15 + 5
    refs = {rid: ref_md5(NAS / rec["rel_path"]) for rid, rec in recs.items()}
    segs = [{"src": str(NAS / recs[x["recording_id"]]["rel_path"]), "info": rec_info(recs[x["recording_id"]]), "in_frame": x["local_in"],
             "n_frames": x["n_frames"], "deinterlace": False} for x in row["segments"]]
    out = tmp_path / "joined.mkv"
    cmd, _, _ = clipper.build_export_cmd(FF, ffmpeg_version_major_minor(FF), segs, out, "native", "lossless_test", seek_mode="input")
    assert subprocess.run(cmd, stderr=subprocess.PIPE).returncode == 0
    assert file_md5(out) == refs[b][10:40] + refs[a][150:165] + refs[a][0:5]


def test_refusals_say_which_piece():
    c = ed()
    a, b, cc_, bad = rec_id("chunk_a.mxf"), rec_id("chunk_b.mxf"), rec_id("chunk_c_after_gap.mxf"), rec_id("truncated.mxf")
    ta, tb, tc_ = timeline(c, a), timeline(c, rec_id("syn_1080i2997_df.mxf")), timeline(c, cc_)
    s = ta["start"]
    r = c.post("/api/exports", json=dict(pieces=[P(a, s + 10, s + 40), P(rec_id("syn_1080i2997_df.mxf"), tb["start"] + 10, tb["start"] + 40)], preset="landscape"))
    assert r.status_code == 422 and "piece 2" in r.text and "frame rate" in r.text, r.text
    r = c.post("/api/exports", json=dict(pieces=[P(a, s + 10, s + 40), P(bad, 0, 10)], preset="landscape"))
    assert r.status_code == 409 and "piece 2" in r.text and "not complete" in r.text, r.text
    r = c.post("/api/exports", json=dict(pieces=[P(a, s + 10, s + 40), P(b, s + 390, tc_["start"] + 20)], preset="landscape"))
    assert r.status_code == 422 and "piece 2" in r.text, r.text                                # piece 2 would cross the missing 30 minutes
    r = c.post("/api/exports", json=dict(pieces=[P(a, s + 40, s + 10)], preset="landscape"))
    assert r.status_code == 422 and "Out must be after In" in r.text, r.text
    r = c.post("/api/exports", json=dict(pieces=[P(a, s + 10 + 6 * k, s + 12 + 6 * k) for k in range(21)], preset="landscape"))
    assert r.status_code == 422 and "too many" in r.text, r.text


def test_a_range_or_pieces_is_required():
    assert ed().post("/api/exports", json=dict(preset="landscape")).status_code == 422
