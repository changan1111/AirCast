"""An INSTANT clip whose Out is in the future: AirCast waits until the live capture has passed Out, then cuts at once, while the recording is
still being written. Every frame is checked against the number painted into the picture."""
import subprocess
import threading
import time

from fastapi.testclient import TestClient

from app import db, services_jobs as jobs
from app.config import get_settings
from app.main import app
from app.services_indexer import scan_once
from app.services_live import ensure_previews
from app.services_pending import resolve_waiting
from .conftest import NAS, drain_jobs, login
from .test_09_live_capture import _decode_codes, pts_gaps
from .test_10_live_clips import GEQ, _row


def test_instant_clip_with_future_out(monkeypatch, tmp_path):
    s = get_settings()
    for k, v in dict(live_preview_idle_s=4, live_preview_segment_s=2, live_preview_height=180, stable_seconds=0).items():
        monkeypatch.setattr(s, k, v)
    src = tmp_path / "src.mxf"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", GEQ, "-t", "10", "-c:v", "mpeg2video", "-b:v", "6M", "-g", "12", "-bf", "2",
                    "-flags", "+cgop", "-sc_threshold", "1000000000", "-pix_fmt", "yuv422p", "-timecode", "10:00:00:00", "-f", "mxf", str(src)], check=True)
    data = src.read_bytes()
    step = max(1, len(data) // 80)

    def writer():
        with open(NAS / "live_future.mxf", "wb", buffering=0) as f:
            for i in range(0, len(data), step):
                f.write(data[i:i + step])
                time.sleep(0.15)
    wt = threading.Thread(target=writer)
    wt.start()
    ed = TestClient(app)
    login(ed, "ed1")
    try:
        rec = None
        for _ in range(30):
            time.sleep(1.2)
            scan_once()
            rec = _row("live_future.mxf")
            if rec and rec["state"] == "UNSTABLE" and rec["generation"] >= 2:
                break
        assert rec and rec["state"] == "UNSTABLE", rec
        rid = rec["id"]
        assert ensure_previews() == 1
        with db.conn() as c:
            job = jobs.claim(c, "test-capture", ["livepreview"])
        from app import worker
        ct = threading.Thread(target=worker.run_job, args=(job,))
        ct.start()

        # an instant clip needs a real Out, not "until the recording ends"
        bad = dict(recording_id=rid, in_tc="10:00:00:10", until_end=True, instant=True, preset="landscape")
        assert ed.post("/api/pending-clips", json=bad).status_code == 422
        # Out (8 s in) has not been written yet: the request is accepted and waits
        r = ed.post("/api/pending-clips", json=dict(recording_id=rid, in_tc="10:00:00:10", out_tc="10:00:08:00", instant=True, preset="landscape", name="future"))
        assert r.status_code == 201 and r.json()["instant"] is True, r.text
        pid = r.json()["id"]
        # an Out that will never exist in this recording
        far = ed.post("/api/pending-clips", json=dict(recording_id=rid, in_tc="10:00:00:10", out_tc="10:00:30:00", instant=True, preset="landscape")).json()["id"]
        with db.conn() as c:
            row = c.execute("SELECT state, export_id FROM pending_clips WHERE id=%s", (pid,)).fetchone()
        assert row["state"] == "waiting" and row["export_id"] is None
    finally:
        wt.join()
    ct.join(timeout=120)
    assert not ct.is_alive()
    assert _row("live_future.mxf")["state"] == "UNSTABLE"                       # still "being written" as far as AirCast knows

    with db.conn() as c:
        done = c.execute("SELECT state, export_id, message FROM pending_clips WHERE id=%s", (pid,)).fetchone()
        n_far = c.execute("SELECT state FROM pending_clips WHERE id=%s", (far,)).fetchone()["state"]
    assert done["state"] == "created" and done["export_id"], done                # made by the capture itself, before the recording ended
    assert n_far == "waiting"                                                    # Out beyond anything captured: keeps waiting
    drain_jobs()
    e = ed.get("/api/exports/%d" % done["export_id"]).json()
    assert e["provisional"] and e["source_kind"] == "live" and e["state"] == "ready" and e["n_frames"] == 191, (e.get("error"), e.get("validation"))   # frames 10..200 inclusive
    assert e["validation"]["checks"]["frames"] == 191 and not e["validation"]["problems"]
    out = tmp_path / "future.mp4"
    out.write_bytes(ed.get("/api/exports/%d/download" % e["id"]).content)
    assert pts_gaps(out) == []                                                   # even playback: no frame held or skipped where capture parts join
    assert _decode_codes("ffmpeg", out) == list(range(10, 201))

    # the recording ends: an Out beyond its last frame keeps waiting (the next chunk may still arrive), and gives up with a reason after the limit
    for _ in range(3):
        scan_once()
    assert _row("live_future.mxf")["state"] == "COMPLETE"
    drain_jobs()                                                                 # proxy + the final-quality re-cut of the instant clip
    resolve_waiting()
    with db.conn() as c:
        f = c.execute("SELECT state, message, export_id FROM pending_clips WHERE id=%s", (far,)).fetchone()
        assert f["state"] == "waiting" and "chunk" in f["message"] and f["export_id"] is None, f
        c.execute("UPDATE pending_clips SET created_at=now() - interval '30 days' WHERE id=%s", (far,))
    resolve_waiting()
    with db.conn() as c:
        f = c.execute("SELECT state, message, export_id FROM pending_clips WHERE id=%s", (far,)).fetchone()
    assert f["state"] == "failed" and "Gave up" in f["message"] and f["export_id"] is None, f
    ensure_previews()                                                            # the indexer's own pass: queues the final-quality re-cut
    drain_jobs()
    with db.conn() as c:                                                         # and the instant clip got its final-quality version
        assert c.execute("SELECT superseded_by FROM exports WHERE id=%s", (done["export_id"],)).fetchone()["superseded_by"]
