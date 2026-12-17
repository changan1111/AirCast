import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app import services_jobs as jobs
from app.config import get_settings
from app.main import app
from .conftest import DATA, NAS, drain_jobs, login, rec_id, wait_export

BACKEND = Path(__file__).resolve().parents[1]


def timeline(c, rid):
    return c.get("/api/recordings/%d/timeline" % rid).json()


def ed():
    c = TestClient(app)
    login(c, "ed1")
    return c


def mk(c, rid, i, o, **kw):
    r = c.post("/api/exports", json=dict(anchor_recording_id=rid, in_frame=i, out_frame=o, preset=kw.pop("preset", "landscape"), **kw))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def start_worker(preset):
    env = dict(os.environ, AIRCAST_EXPORT_X264_PRESET=preset, AIRCAST_MAX_CONCURRENT_FFMPEG="1")
    return subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=str(BACKEND), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


@pytest.mark.acc("T11", "Server restart during processing", "worker process SIGKILLed while exporting a 40 s clip (slow preset)",
                 "after restart the job is recovered automatically (attempt 2), export completes and validates, one output file, no partial files left")
def test_worker_killed_mid_export_recovers(acc):
    c = ed()
    long_id = rec_id("long_1080i25.mxf")
    t = timeline(c, long_id)
    eid = mk(c, long_id, t["start"] + 10, t["start"] + 990, name="long recovery test")
    w1 = start_worker("veryslow")
    try:
        t0 = time.time()
        prog = 0
        while time.time() - t0 < 120:
            e = c.get("/api/exports/%d" % eid).json()
            prog = e.get("progress") or 0
            if e["state"] == "running" and prog > 0.02:
                break
            time.sleep(0.5)
        assert e["state"] == "running" and prog > 0.02, (e["state"], prog)
        w1.kill()                                  # simulate power cut / OOM kill / docker restart
        w1.wait()
    finally:
        if w1.poll() is None:
            w1.kill()
    with db.conn() as cn:
        j = cn.execute("SELECT state, attempts FROM jobs WHERE id=(SELECT job_id FROM exports WHERE id=%s)", (eid,)).fetchone()
    assert j["state"] == "running"                 # orphaned, as it would be after a crash
    parts_before = list((DATA / "tmp").glob("export_%d.mp4.part" % eid))
    w2 = start_worker("ultrafast")
    try:
        e = wait_export(c, eid, timeout=300)
    finally:
        w2.terminate()
        w2.wait(timeout=20)
    assert e["state"] == "ready", e
    assert e["validation"]["problems"] == [] and e["validation"]["checks"]["frames"] == 980
    with db.conn() as cn:
        j = cn.execute("SELECT state, attempts FROM jobs WHERE id=%s", (e["job_id"],)).fetchone()
        n_exports = cn.execute("SELECT count(*) AS n FROM exports WHERE name='long recovery test'").fetchone()["n"]
    outs = list((DATA / "exports").glob("%d.mp4" % eid))
    assert j["state"] == "succeeded" and j["attempts"] == 2 and n_exports == 1 and len(outs) == 1
    assert not list((DATA / "tmp").glob("export_%d.mp4.part" % eid))
    acc.actual = "worker killed at progress %.0f%%; restart recovered the job (attempts=%d), export ready with %d frames; %d output file, 0 partial files (partial before restart: %d)" % (
        prog * 100, j["attempts"], e["validation"]["checks"]["frames"], len(outs), len(parts_before))


@pytest.mark.acc("T12", "Job recovery by lease expiry (worker lost, no restart on that host)", "running job with a stale heartbeat",
                 "requeued automatically; after max attempts marked failed with a clear reason")
def test_stale_heartbeat_recovery(acc):
    with db.conn() as cn:
        j, _ = jobs.enqueue(cn, "proxy", {"recording_id": 0}, dedupe_key="stale-test-1", max_attempts=2)
        cn.execute("UPDATE jobs SET state='running', attempts=1, locked_by='ghost-1', heartbeat_at=now()-interval '10 minutes' WHERE id=%s", (j,))
        assert jobs.requeue_stale(cn, 90) >= 1
        r = cn.execute("SELECT state, error FROM jobs WHERE id=%s", (j,)).fetchone()
        assert r["state"] == "queued" and "recovered" in r["error"]
        cn.execute("UPDATE jobs SET state='running', attempts=2, heartbeat_at=now()-interval '10 minutes' WHERE id=%s", (j,))
        jobs.requeue_stale(cn, 90)
        r = cn.execute("SELECT state, error FROM jobs WHERE id=%s", (j,)).fetchone()
        assert r["state"] == "failed" and "attempts exhausted" in r["error"]
        acc.actual = "stale job -> queued ('%s'); after attempts exhausted -> failed" % "worker lost; job recovered"


def test_claim_is_exclusive_under_concurrency():
    with db.conn() as cn:
        ids = [jobs.enqueue(cn, "proxy", {"recording_id": 0, "n": k}, dedupe_key="claim-%d" % k, priority=900)[0] for k in range(24)]
    got, lock = [], threading.Lock()

    def worker(name):
        while True:
            with db.conn() as cn:
                j = jobs.claim(cn, name)
            if not j:
                return
            with lock:
                got.append(j["id"])
    ths = [threading.Thread(target=worker, args=("w%d" % k,)) for k in range(6)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    mine = [g for g in got if g in ids]
    assert len(mine) == len(set(mine)) == 24
    with db.conn() as cn:
        cn.execute("UPDATE jobs SET state='cancelled' WHERE id = ANY(%s)", (ids,))


def test_enqueue_dedupe():
    with db.conn() as cn:
        a, ca = jobs.enqueue(cn, "proxy", {"recording_id": 0}, dedupe_key="dup-key")
        b, cb = jobs.enqueue(cn, "proxy", {"recording_id": 0}, dedupe_key="dup-key")
        assert a == b and ca and not cb
        cn.execute("UPDATE jobs SET state='succeeded' WHERE id=%s", (a,))
        c2, cc = jobs.enqueue(cn, "proxy", {"recording_id": 0}, dedupe_key="dup-key")   # finished jobs do not block a new one
        assert cc and c2 != a
        cn.execute("UPDATE jobs SET state='cancelled' WHERE id=%s", (c2,))


@pytest.mark.acc("T10b", "NAS disconnection during an export; automatic recovery", "NAS root unavailable when the worker starts the job, restored later",
                 "job requeued with a NAS error (not failed), export completes after reconnect; originals untouched")
def test_nas_outage_during_export(acc):
    c = ed()
    a = rec_id("chunk_a.mxf")
    t = timeline(c, a)
    eid = mk(c, a, t["start"] + 5, t["start"] + 45, name="nas outage")
    moved = NAS.parent / "nas_away2"
    os.rename(NAS, moved)
    try:
        drain_jobs()
        e = c.get("/api/exports/%d" % eid).json()
        assert e["state"] == "queued" and "NAS" in (e["error"] or "") or "not reachable" in (e["error"] or ""), e
        with db.conn() as cn:
            j = cn.execute("SELECT state, attempts, error FROM jobs WHERE id=%s", (e["job_id"],)).fetchone()
        assert j["state"] == "queued" and j["attempts"] == 1
    finally:
        os.rename(moved, NAS)
    time.sleep(1.5)
    drain_jobs()
    e = wait_export(c, eid, timeout=60)
    assert e["state"] == "ready", e
    acc.actual = "outage: job requeued (attempt 1, error '%s'); after reconnect export ready (%d frames)" % (j["error"][:60], e["validation"]["checks"]["frames"])


@pytest.mark.acc("T19", "Storage exhaustion is handled", "free disk below the minimum while creating and while processing",
                 "creation refused with 507; running job requeued (not failed, no partial file); completes when space returns")
def test_storage_exhaustion(acc):
    c = ed()
    s = get_settings()
    a = rec_id("chunk_a.mxf")
    t = timeline(c, a)
    eid = mk(c, a, t["start"] + 11, t["start"] + 41, name="disk test")
    old = s.min_free_gb
    s.min_free_gb = 10 ** 9
    try:
        r = c.post("/api/exports", json=dict(anchor_recording_id=a, in_frame=t["start"] + 100, out_frame=t["start"] + 120, preset="landscape"))
        assert r.status_code == 507, r.text
        drain_jobs()
        e = c.get("/api/exports/%d" % eid).json()
        assert e["state"] == "queued" and "disk" in (e["error"] or "")
        assert not list((DATA / "tmp").glob("export_%d*" % eid))
        st = TestClient(app)
        login(st, "admin1")
        assert st.get("/api/admin/status").json()["disk"]["ok"] is False
    finally:
        s.min_free_gb = old
    time.sleep(1.5)
    drain_jobs()
    e = wait_export(c, eid, timeout=60)
    assert e["state"] == "ready"
    acc.actual = "507 on create; job requeued with '%s'; after space returned export ready" % "insufficient free disk space"


def test_cancel_running_export_leaves_no_files():
    c = ed()
    long_id = rec_id("long_1080i25.mxf")
    t = timeline(c, long_id)
    eid = mk(c, long_id, t["start"] + 5, t["start"] + 900, name="cancel me")
    w = start_worker("veryslow")
    try:
        t0 = time.time()
        while time.time() - t0 < 90:
            e = c.get("/api/exports/%d" % eid).json()
            if e["state"] == "running" and (e["progress"] or 0) > 0.01:
                break
            time.sleep(0.5)
        assert e["state"] == "running"
        assert c.post("/api/exports/%d/cancel" % eid).json()["result"] == "cancelling"
        e = wait_export(c, eid, timeout=60)
    finally:
        w.terminate()
        w.wait(timeout=20)
    assert e["state"] == "cancelled"
    assert not list((DATA / "tmp").glob("export_%d*" % eid)) and not list((DATA / "exports").glob("%d.mp4" % eid))
    assert c.post("/api/exports/%d/retry" % eid).status_code == 200      # a cancelled export can be retried
    with db.conn() as cn:
        cn.execute("UPDATE jobs SET state='cancelled' WHERE id=(SELECT job_id FROM exports WHERE id=%s)", (eid,))
        cn.execute("UPDATE exports SET state='cancelled' WHERE id=%s", (eid,))
