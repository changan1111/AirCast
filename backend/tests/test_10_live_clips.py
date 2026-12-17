"""Instant clips end to end: a recording is WRITTEN while the test runs; AirCast follows it, makes a clip in seconds from the live capture,
then re-cuts the same frames from the finished original. Every frame is checked against the number painted into the picture."""
import os
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import db, services_jobs as jobs
from app.config import get_settings
from app.main import app
from app.services_indexer import scan_once
from app.services_live import ensure_previews, finalize_live_clips
from . import conftest as K
from .test_09_live_capture import _decode_codes, pts_gaps
from .conftest import NAS, drain_jobs, login

GEQ = "color=c=black:s=320x180:r=25,format=gray,geq=lum='if(lt(X\\,160)\\,mod(N\\,16)*16+8\\,floor(N/16)*16+8)'"


def client(user):
    c = TestClient(app)
    login(c, user)
    return c


def _row(name):
    with db.conn() as c:
        return c.execute("SELECT * FROM recordings WHERE filename=%s", (name,)).fetchone()


def test_instant_clip_then_final_quality_recut(monkeypatch, tmp_path):
    s = get_settings()
    for k, v in dict(live_preview_idle_s=4, live_preview_segment_s=2, live_preview_height=180, stable_seconds=0).items():
        monkeypatch.setattr(s, k, v)
    src = tmp_path / "src.mxf"                                              # 10 s, 250 frames, closed GOPs, start timecode 10:00:00:00
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", GEQ, "-t", "10", "-c:v", "mpeg2video", "-b:v", "6M", "-g", "12", "-bf", "2",
                    "-flags", "+cgop", "-sc_threshold", "1000000000", "-pix_fmt", "yuv422p", "-timecode", "10:00:00:00", "-f", "mxf", str(src)], check=True)
    data = src.read_bytes()
    live = NAS / "live_growing.mxf"
    step = max(1, len(data) // 80)

    def writer():                                                           # a recorder: appends a little every 0.15 s
        with open(live, "wb", buffering=0) as f:
            for i in range(0, len(data), step):
                f.write(data[i:i + step])
                time.sleep(0.15)
    wt = threading.Thread(target=writer)
    wt.start()
    try:
        deadline = time.time() + 40
        rec = None
        while time.time() < deadline:                                       # the indexer sees the file growing: two scans with growth between
            time.sleep(1.2)
            scan_once()
            rec = _row("live_growing.mxf")
            if rec and rec["state"] == "UNSTABLE" and rec["generation"] >= 2:
                break
        assert rec and rec["state"] == "UNSTABLE" and rec["generation"] >= 2, rec
        rid = rec["id"]
        assert ensure_previews() == 1 and ensure_previews() == 0            # one capture job per growing recording

        with db.conn() as c:
            job = jobs.claim(c, "test-capture", ["livepreview"])
        assert job
        from app import worker
        ct = threading.Thread(target=worker.run_job, args=(job,))
        ct.start()
        ed, appr = client("ed1"), client("appr")

        seen_while_writing = 0                                              # the preview must exist BEFORE the recording ends
        t_end = time.time() + 60
        while time.time() < t_end and wt.is_alive():
            d = ed.get("/api/live/%d" % rid)
            if d.status_code == 200 and d.json()["segments"]:
                seen_while_writing = len(d.json()["segments"])
                break
            time.sleep(0.5)
        assert seen_while_writing >= 1 and wt.is_alive(), "no preview part appeared while the file was still being written"
        li = ed.get("/api/live").json()
        assert li["enabled"] and any(x["id"] == rid for x in li["items"])
        seg0 = ed.get("/api/live/%d" % rid).json()["segments"][0]["name"]
        assert ed.get("/api/live/%d/seg/%s" % (rid, seg0)).status_code == 200
        assert ed.get("/api/live/%d/seg/..%%2Fmeta.json" % rid).status_code == 404
        assert ed.get("/api/live/%d/seg/seg_99999.mp4" % rid).status_code == 404            # only finished parts are served
        assert client("ed1").get("/api/live/%d/tc?seconds=61.2" % rid).json()["tc"] == "10:01:01:05"
    finally:
        wt.join()
    ct.join(timeout=120)
    assert not ct.is_alive()
    assert _row("live_growing.mxf")["state"] == "UNSTABLE"                  # no scan since it stopped growing: still "being written"

    # ---- an instant clip from the live capture
    body = dict(in_tc="10:00:02:10", out_tc="10:00:04:09", preset="landscape", name="instant")          # frames 60..109 = 50 frames
    assert appr.post("/api/live/%d/clips" % rid, json=body).status_code == 403
    assert ed.post("/api/live/%d/clips" % rid, json=dict(body, in_tc="10:00:05:00", out_tc="10:00:30:00")).status_code == 409   # beyond what is captured
    assert ed.post("/api/live/%d/clips" % rid, json=dict(body, in_tc="09:00:00:00", out_tc="09:00:05:00")).status_code in (409, 422)
    assert ed.post("/api/live/%d/clips" % rid, json=dict(body, in_tc="nonsense")).status_code == 422
    r = ed.post("/api/live/%d/clips" % rid, json=body)
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["provisional"] is True and j["source_kind"] == "live" and j["n_frames"] == 50
    assert ed.post("/api/live/%d/clips" % rid, json=body).json().get("deduplicated")
    drain_jobs()
    e = ed.get("/api/exports/%d" % j["id"]).json()
    assert e["state"] == "ready" and e["validation"]["checks"]["frames"] == 50 and not e["validation"]["problems"], e
    assert "provisional" in e["validation"]
    out1 = tmp_path / "instant.mp4"
    out1.write_bytes(ed.get("/api/exports/%d/download" % j["id"]).content)
    assert pts_gaps(out1) == []
    assert _decode_codes("ffmpeg", out1) == list(range(60, 110))            # every frame is the frame that was asked for

    # ---- the recording ends: the indexer finishes it, then AirCast re-cuts the same frames from the ORIGINAL
    for _ in range(3):
        scan_once()
    rec = _row("live_growing.mxf")
    assert rec["state"] == "COMPLETE" and rec["n_frames"] == 250, rec["state"]
    assert ed.post("/api/live/%d/clips" % rid, json=dict(body, name="late")).status_code == 409           # finished: use the editor
    assert finalize_live_clips() is None
    with db.conn() as c:
        assert c.execute("SELECT superseded_by FROM exports WHERE id=%s", (j["id"],)).fetchone()["superseded_by"] is None   # waits for the verified preview
    drain_jobs()                                                            # builds the proxy
    finalize_live_clips()
    with db.conn() as c:
        fin = c.execute("SELECT superseded_by FROM exports WHERE id=%s", (j["id"],)).fetchone()["superseded_by"]
        assert fin and c.execute("SELECT count(*) AS n FROM audit_log WHERE action='export.final_queued'").fetchone()["n"] >= 1
    finalize_live_clips()                                                   # never queues a second final
    with db.conn() as c:
        assert c.execute("SELECT count(*) AS n FROM exports WHERE name LIKE %s", ("instant (final)",)).fetchone()["n"] == 1
    drain_jobs()
    f = ed.get("/api/exports/%d" % fin).json()
    assert f["state"] == "ready" and not f["provisional"] and f["source_kind"] == "file" and f["n_frames"] == 50, f
    out2 = tmp_path / "final.mp4"
    out2.write_bytes(ed.get("/api/exports/%d/download" % fin).content)
    assert _decode_codes("ffmpeg", out2) == list(range(60, 110))            # the same pictures, from the original file
