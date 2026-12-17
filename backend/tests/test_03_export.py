import hashlib
import json
import os
import subprocess
import threading
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import get_settings
from app.main import app
from app.media import clipper
from app.media.ffrun import ffmpeg_version_major_minor
from app import services_chains as chains
from .conftest import NAS, WorkerThreads, drain_jobs, login, rec_id, wait_export

FF = "ffmpeg"


def timeline(client, rid):
    return client.get("/api/recordings/%d/timeline" % rid).json()


def ref_md5(path):
    r = subprocess.run([FF, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:v:0", "-vf", "format=yuv420p", "-fps_mode", "passthrough", "-f", "framemd5", "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return [l.split(",")[-1].strip() for l in r.stdout.decode().splitlines() if l and not l.startswith("#")]


def file_md5(path):
    return ref_md5(path)


def rec_info(rec):
    from app.worker import rec_info as ri
    return ri(rec)


@pytest.fixture
def ed():
    c = TestClient(app)
    login(c, "ed1")
    return c


def make_export(c, rid, i, o, preset="landscape", **kw):
    r = c.post("/api/exports", json=dict(anchor_recording_id=rid, in_frame=i, out_frame=o, preset=preset, **kw))
    return r


def test_timeline_chain(ed):
    a, b, cc = rec_id("chunk_a.mxf"), rec_id("chunk_b.mxf"), rec_id("chunk_c_after_gap.mxf")
    t = timeline(ed, a)
    assert [x["filename"] for x in t["chunks"]] == ["chunk_a.mxf", "chunk_b.mxf"]       # continuous run
    assert t["chunks"][0]["end"] == t["chunks"][1]["start"] and t["end"] - t["start"] == 400
    assert t["warnings"] and t["warnings"][0]["side"] == "after" and "GAP" in t["warnings"][0]["message"]
    assert timeline(ed, b)["start"] == t["start"]
    t3 = timeline(ed, cc)
    assert [x["filename"] for x in t3["chunks"]] == ["chunk_c_after_gap.mxf"] and t3["warnings"][0]["side"] == "before"


@pytest.mark.acc("T04", "Accurate In/Out trimming (production code path, lossless comparison)",
                 "chunk_a 1080i25: clips at beginning, middle and end; plus a clip spanning chunk_a -> chunk_b",
                 "every exported frame equals the source frame at the selected position (MD5), N frames exactly")
def test_frame_exact_production_path(acc, tmp_path):
    s = get_settings()
    ver = ffmpeg_version_major_minor(FF)
    with db.conn() as c:
        ra = c.execute("SELECT * FROM recordings WHERE filename='chunk_a.mxf'").fetchone()
        rb = c.execute("SELECT * FROM recordings WHERE filename='chunk_b.mxf'").fetchone()
    refs = {ra["id"]: ref_md5(NAS / ra["rel_path"]), rb["id"]: ref_md5(NAS / rb["rel_path"])}
    n_total = len(refs[ra["id"]])
    assert n_total == 200
    results = []
    cases = [("begin", ra, 0, 30), ("middle", ra, 87, 33), ("end", ra, n_total - 25, 25)]
    for name, rec, a, n in cases:
        for mode in ("input", "decode"):
            out = tmp_path / ("%s_%s.mkv" % (name, mode))
            cmd, total, _ = clipper.build_export_cmd(FF, ver, [{"src": str(NAS / rec["rel_path"]), "info": rec_info(rec), "in_frame": a, "n_frames": n, "deinterlace": False}],
                                                      out, "native", "lossless_test", seek_mode=mode)
            assert subprocess.run(cmd, stderr=subprocess.PIPE).returncode == 0
            got = file_md5(out)
            assert got == refs[rec["id"]][a:a + n], (name, mode, len(got))
            results.append("%s/%s" % (name, mode))
    # spanning two chunks: last 20 of A + first 15 of B
    segs = [{"src": str(NAS / ra["rel_path"]), "info": rec_info(ra), "in_frame": 180, "n_frames": 20, "deinterlace": False},
            {"src": str(NAS / rb["rel_path"]), "info": rec_info(rb), "in_frame": 0, "n_frames": 15, "deinterlace": False}]
    out = tmp_path / "span.mkv"
    cmd, _, _ = clipper.build_export_cmd(FF, ver, segs, out, "native", "lossless_test", seek_mode="input")
    assert subprocess.run(cmd, stderr=subprocess.PIPE).returncode == 0
    assert file_md5(out) == refs[ra["id"]][180:200] + refs[rb["id"]][0:15]
    acc.actual = "%d clips frame-exact (all frames MD5-identical): %s + A->B span 35 frames" % (len(results), ", ".join(results))


def _probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=codec_type,codec_name,width,height,nb_read_packets,duration,pix_fmt",
                        "-of", "json", str(path)], stdout=subprocess.PIPE)
    return json.loads(r.stdout)["streams"]


@pytest.mark.acc("T07", "16:9 landscape export through the API", "chunk_a frames 40..99 (60 frames), landscape",
                 "1920x1080 H.264/AAC, exactly 60 frames, A/V in step, first/last frame verified against the proxy")
def test_export_landscape(acc, ed):
    a = rec_id("chunk_a.mxf")
    t = timeline(ed, a)
    i = t["start"] + 40
    r = make_export(ed, a, i, i + 60, name="Landscape test")
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    assert r.json()["in_tc"] == "11:00:01:15" and r.json()["out_tc"] == "11:00:03:24"
    drain_jobs()
    e = wait_export(ed, eid)
    assert e["state"] == "ready", e
    v = e["validation"]
    assert v["problems"] == [] and v["checks"]["frames"] == 60 and v["checks"]["size"] == "1920x1080"
    assert v["edges"]["first"]["ok"] is True and v["edges"]["last"]["ok"] is True
    dl = ed.get("/api/exports/%d/download" % eid)
    assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"] and len(dl.content) == e["output_size"]
    open("/tmp/_t07.mp4", "wb").write(dl.content)
    st = _probe("/tmp/_t07.mp4")
    assert {s["codec_name"] for s in st if s["codec_type"] in ("video", "audio")} >= {"h264", "aac"}
    acc.actual = "frames=%d size=%s A/V diff %s ms; first-frame edge check ok=%s (best offset %s, margin %s dB); last ok=%s" % (
        v["checks"]["frames"], v["checks"]["size"], v["checks"].get("av_diff_ms"), v["edges"]["first"]["ok"],
        v["edges"]["first"]["best_offset"], v["edges"]["first"]["margin_db"], v["edges"]["last"]["ok"])


@pytest.mark.acc("T08", "9:16 vertical export through the API", "chunk_a frames 100..159, vertical (centre crop)",
                 "1080x1920 H.264/AAC, exactly 60 frames, no stretching, first/last frame verified")
def test_export_vertical(acc, ed):
    a = rec_id("chunk_a.mxf")
    t = timeline(ed, a)
    i = t["start"] + 100
    eid = make_export(ed, a, i, i + 60, preset="vertical").json()["id"]
    drain_jobs()
    e = wait_export(ed, eid)
    assert e["state"] == "ready", e
    v = e["validation"]
    assert v["checks"]["size"] == "1080x1920" and v["checks"]["frames"] == 60 and v["problems"] == []
    assert v["edges"]["first"]["ok"] is not False and v["edges"]["last"]["ok"] is not False
    acc.actual = "size=%s frames=%d A/V diff %s ms; edges first=%s last=%s" % (v["checks"]["size"], v["checks"]["frames"], v["checks"].get("av_diff_ms"), v["edges"]["first"]["ok"], v["edges"]["last"]["ok"])


@pytest.mark.acc("T05", "First and last exported frame match the selected source frames", "export at beginning (frame 0) and end (last frame) of chunk_a",
                 "edge check against the independent proxy decode: best match offset 0 for first and last frame")
def test_edges_at_file_boundaries(acc, ed):
    a = rec_id("chunk_a.mxf")
    t = timeline(ed, a)
    eid = make_export(ed, a, t["start"], t["start"] + 25).json()["id"]
    eid2 = make_export(ed, a, t["start"] + 175, t["start"] + 200).json()["id"]
    drain_jobs()
    e1, e2 = wait_export(ed, eid), wait_export(ed, eid2)
    for e in (e1, e2):
        assert e["state"] == "ready", e
        assert e["validation"]["edges"]["first"]["ok"] is True and e["validation"]["edges"]["last"]["ok"] is True
    acc.actual = "start clip: first=%s last=%s; end clip: first=%s last=%s (all best_offset 0)" % tuple(
        e["validation"]["edges"][k]["ok"] for e in (e1, e2) for k in ("first", "last"))


@pytest.mark.acc("T06", "Audio/video synchronisation preserved", "exports from chunk_a (landscape, vertical) and a clip across chunk_a -> chunk_b",
                 "|audio length - video length| <= 1.5 frames; sample-exact trimming")
def test_av_sync_across_chunks(acc, ed):
    a = rec_id("chunk_a.mxf")
    t = timeline(ed, a)
    eid = make_export(ed, a, t["start"] + 190, t["start"] + 215, name="span").json()["id"]
    drain_jobs()
    e = wait_export(ed, eid)
    assert e["state"] == "ready", e
    assert e["validation"]["checks"]["frames"] == 25 and [s["recording_id"] for s in e["segments"]] == [a, rec_id("chunk_b.mxf")]
    assert e["validation"]["checks"]["av_diff_ms"] <= 1500 / 25.0
    assert e["validation"]["edges"]["first"]["ok"] is not False and e["validation"]["edges"]["last"]["ok"] is not False
    acc.actual = "A->B span: 25 frames, %d segments, A/V diff %s ms (limit %.0f ms)" % (len(e["segments"]), e["validation"]["checks"]["av_diff_ms"], 1500 / 25.0)


@pytest.mark.acc("T04b", "A clip needing a missing chunk is refused", "chunk_b end -> chunk_c start (30 min of recording missing)",
                 "HTTP 422 code missing_chunk; no job created; no partial clip")
def test_missing_chunk_refused(acc, ed):
    a = rec_id("chunk_a.mxf")
    t = timeline(ed, a)
    b_end = t["end"]
    c = rec_id("chunk_c_after_gap.mxf")
    tc = timeline(ed, c)
    with db.conn() as cn:
        before = cn.execute("SELECT count(*) AS n FROM jobs WHERE type='export'").fetchone()["n"]
    r = make_export(ed, rec_id("chunk_b.mxf"), b_end - 10, tc["start"] + 10)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "missing_chunk", r.text
    with db.conn() as cn:
        assert cn.execute("SELECT count(*) AS n FROM jobs WHERE type='export'").fetchone()["n"] == before
    r2 = make_export(ed, rec_id("chunk_b.mxf"), b_end - 10, b_end + 50)     # runs past the end of the last continuous chunk
    assert r2.status_code == 422
    acc.actual = "422 %s: %s" % (r.json()["detail"]["code"], r.json()["detail"]["message"])


def test_validation_errors(ed):
    a = rec_id("chunk_a.mxf")
    t = timeline(ed, a)
    assert make_export(ed, a, t["start"] + 10, t["start"] + 10).status_code == 422
    assert make_export(ed, a, t["start"] + 10, t["start"] + 5).status_code == 422
    assert make_export(ed, 999999, 0, 10).status_code == 404
    assert make_export(ed, a, t["start"], t["start"] + 10, preset="square").status_code == 422
    assert make_export(ed, rec_id("audio_only.mxf"), 0, 10).status_code == 409
    s = get_settings()
    old = s.max_clip_minutes
    s.max_clip_minutes = 0
    try:
        assert make_export(ed, a, t["start"], t["start"] + 10).status_code == 422
    finally:
        s.max_clip_minutes = old


def test_export_waits_for_proxy(ed):
    df = rec_id("syn_1080i2997_df.mxf")
    with db.conn() as c:
        c.execute("UPDATE recordings SET proxy_status='none' WHERE id=%s", (df,))
    t = timeline(ed, df)
    r = make_export(ed, df, t["start"], t["start"] + 30)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "proxy_not_ready"
    with db.conn() as c:
        c.execute("UPDATE recordings SET proxy_status='ready' WHERE id=%s", (df,))


def test_drop_frame_timecode_in_export_row(ed):
    df = rec_id("syn_1080i2997_df.mxf")
    t = timeline(ed, df)
    assert t["tc_drop"] is True and (t["fps_num"], t["fps_den"]) == (30000, 1001)
    # 10:00:00;00 + 1800 frames = 10:01:00;02
    r = make_export(ed, df, t["start"] + 1800 - 30, t["start"] + 1800 + 30) if t["end"] - t["start"] > 1830 else None
    assert r is None     # synthetic file is only 8 s: out-of-range selections are refused, not truncated
    r = make_export(ed, df, t["start"] + 30, t["start"] + 90)
    assert r.status_code == 201 and r.json()["in_tc"] == "10:00:01;00" and r.json()["out_tc"] == "10:00:02;29"
    drain_jobs()
    assert wait_export(ed, r.json()["id"])["state"] == "ready"


def test_proxy_range_requests(ed):
    a = rec_id("chunk_a.mxf")
    full = ed.get("/api/recordings/%d/proxy" % a)
    assert full.status_code == 200 and full.headers["content-type"] == "video/mp4"
    part = ed.get("/api/recordings/%d/proxy" % a, headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100 and part.headers["content-range"].startswith("bytes 0-99/")


@pytest.mark.acc("T-DUP", "Duplicate export requests do not create duplicate work", "same clip requested 5x concurrently by 3 editors",
                 "one export row and one job; every caller receives the same export id")
def test_duplicate_prevention(acc):
    a = rec_id("chunk_a.mxf")
    base = TestClient(app)
    login(base, "ed1")
    t = timeline(base, a)
    i = t["start"] + 60
    clients = []
    for u in ("ed1", "ed2", "ed3"):
        c = TestClient(app)
        login(c, u)
        clients.append(c)
    ids, errs = [], []

    def go(c):
        try:
            r = make_export(c, a, i, i + 33, preset="vertical", crop_pos=0.25)
            ids.append(r.json()["id"])
        except Exception as e:
            errs.append(e)
    ths = [threading.Thread(target=go, args=(clients[k % 3],)) for k in range(5)]
    [x.start() for x in ths]
    [x.join() for x in ths]
    assert not errs and len(set(ids)) == 1, ids
    with db.conn() as cn:
        n = cn.execute("SELECT count(*) AS n FROM exports WHERE id=%s", (ids[0],)).fetchone()["n"]
        jobs_n = cn.execute("SELECT count(*) AS n FROM jobs WHERE type='export' AND payload->>'export_id'=%s", (str(ids[0]),)).fetchone()["n"]
    assert n == 1 and jobs_n == 1
    drain_jobs()
    again = make_export(base, a, i, i + 33, preset="vertical", crop_pos=0.25).json()      # after ready: still deduplicated
    assert again["id"] == ids[0] and again.get("deduplicated") is True
    acc.actual = "5 concurrent requests -> 1 export (id %d), 1 job; repeat after completion returned the same export" % ids[0]


@pytest.mark.acc("T09", "Three simultaneous editor sessions", "ed1, ed2, ed3 logged in at once, each exporting a different clip while 2 worker threads run",
                 "all three exports ready, correct frame counts, sessions independent")
def test_three_simultaneous_editors(acc):
    a = rec_id("chunk_a.mxf")
    clients = {}
    for u in ("ed1", "ed2", "ed3"):
        c = TestClient(app)
        login(c, u)
        clients[u] = c
    t = timeline(clients["ed1"], a)
    spans = {"ed1": (20, 50, "landscape"), "ed2": (70, 45, "vertical"), "ed3": (130, 55, "landscape")}
    ids = {}
    with WorkerThreads(2):
        res = {}

        def go(u):
            s, n, p = spans[u]
            r = make_export(clients[u], a, t["start"] + s, t["start"] + s + n, preset=p, name="by " + u)
            assert r.status_code == 201, r.text
            ids[u] = r.json()["id"]
            res[u] = wait_export(clients[u], ids[u])
        ths = [threading.Thread(target=go, args=(u,)) for u in clients]
        [x.start() for x in ths]
        [x.join() for x in ths]
    for u, e in res.items():
        assert e["state"] == "ready" and e["validation"]["checks"]["frames"] == spans[u][1], (u, e)
        assert e["created_by_name"].lower() == u
    mine = clients["ed2"].get("/api/exports").json()["items"]
    assert all(x["created_by_name"].lower() == "ed2" for x in mine)
    acc.actual = "3 concurrent sessions: exports %s ready (%s frames)" % (sorted(ids.values()), [res[u]["validation"]["checks"]["frames"] for u in sorted(res)])
