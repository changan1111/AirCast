import os
import time

import pytest

from app import db
from app.config import get_settings
from app.services_indexer import scan_once
from .conftest import NAS, drain_jobs, rec_id


def state_of(fn):
    with db.conn() as c:
        return c.execute("SELECT state, state_reasons, proxy_status, n_frames, n_frames_source, interlaced, start_tc, tc_drop, generation FROM recordings WHERE filename=%s", (fn,)).fetchone()


@pytest.mark.acc("T01", "Valid MXF input is indexed and listed as complete", "chunks/chunk_a.mxf (1080i25 MPEG-2, TC 11:00:00:00)",
                 "state COMPLETE, 200 frames, interlaced, start TC read, proxy ready")
def test_valid_mxf(acc):
    r = state_of("chunk_a.mxf")
    assert r["state"] == "COMPLETE"
    assert r["interlaced"] is True and r["start_tc"] == "11:00:00:00"
    assert r["proxy_status"] == "ready" and r["n_frames_source"] == "decoded" and r["n_frames"] == 200
    acc.actual = "COMPLETE, frames=%d (decoded), interlaced=%s, TC=%s, proxy=%s" % (r["n_frames"], r["interlaced"], r["start_tc"], r["proxy_status"])


@pytest.mark.acc("T02", "Unsupported MXF input is rejected with a reason", "misc/audio_only.mxf (no video stream)",
                 "not COMPLETE, reason recorded, never listed as completed")
def test_unsupported():
    r = state_of("audio_only.mxf")
    assert r["state"] in ("INVALID", "INCOMPLETE_SUSPECT")
    assert r["state_reasons"]


@pytest.mark.acc("T03", "Corrupted / truncated recording is not listed as complete", "corrupt/truncated.mxf (55% of chunk_a)",
                 "state INVALID or INCOMPLETE_SUSPECT, reason logged, hidden from default library")
def test_corrupt(acc, client):
    from .conftest import login
    r = state_of("truncated.mxf")
    assert r["state"] in ("INVALID", "INCOMPLETE_SUSPECT"), r
    login(client)
    names = [x["filename"] for x in client.get("/api/recordings").json()["items"]]
    assert "truncated.mxf" not in names and "audio_only.mxf" not in names and "chunk_a.mxf" in names
    allr = client.get("/api/recordings?state=all&q=truncated").json()["items"]
    assert allr and allr[0]["state"] != "COMPLETE"
    acc.actual = "state=%s reasons=%s" % (r["state"], r["state_reasons"])


def test_events_log_reasons():
    with db.conn() as c:
        ev = c.execute("SELECT kind, detail FROM recording_events WHERE recording_id=%s ORDER BY id", (rec_id("chunk_a.mxf"),)).fetchall()
    kinds = [e["kind"] for e in ev]
    assert "HELD" in kinds and "ACCEPTED" in kinds and "PROXY_READY" in kinds


def test_29_97_drop_frame_start_tc():
    r = state_of("syn_1080i2997_df.mxf")
    assert r["state"] == "COMPLETE" and r["tc_drop"] is True and r["start_tc"] == "10:00:00;00"


@pytest.mark.acc("T-GROW", "Growing file is held back, then accepted when it stops changing", "file appended to between scans",
                 "UNSTABLE while size changes; COMPLETE only after unchanged for the stable window")
def test_growing_file(acc, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "stable_seconds", 3)
    d = NAS / "growing"
    d.mkdir(exist_ok=True)
    src = (NAS / "chunks/chunk_a.mxf").read_bytes()
    f = d / "live.mxf"
    f.write_bytes(src[: len(src) // 2])
    scan_once()
    assert state_of("live.mxf")["state"] == "UNSTABLE"
    f.write_bytes(src[: int(len(src) * 0.8)])            # still growing
    scan_once()
    time.sleep(1)
    f.write_bytes(src)                                      # finished
    scan_once()
    assert state_of("live.mxf")["state"] == "UNSTABLE"      # changed again: window restarts
    time.sleep(3.2)
    scan_once()
    st = state_of("live.mxf")
    assert st["state"] == "COMPLETE", st
    acc.actual = "UNSTABLE while changing; COMPLETE after 3 s unchanged (generation=%d)" % st["generation"]


def test_original_modified_after_acceptance_bumps_generation(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "stable_seconds", 0)
    before = state_of("live.mxf")
    p = NAS / "growing/live.mxf"
    with open(p, "ab") as f:         # simulate an unexpected modification of a recording
        f.write(b"\0" * 16)
    scan_once()
    after = state_of("live.mxf")
    assert after["generation"] == before["generation"] + 1 and after["state"] == "UNSTABLE" and after["proxy_status"] == "none"


@pytest.mark.acc("T10", "NAS disconnection does not mark recordings missing; recovery is automatic", "NAS root renamed away, scanned, restored",
                 "no recording becomes MISSING during the outage; nas status ok=false; normal after reconnect")
def test_nas_outage_indexer(acc):
    moved = NAS.parent / "nas_away"
    os.rename(NAS, moved)
    try:
        st = scan_once()
        assert st["nas_ok"] is False
        with db.conn() as c:
            n_missing = c.execute("SELECT count(*) AS n FROM recordings WHERE state='MISSING'").fetchone()["n"]
            nas = c.execute("SELECT value FROM system_state WHERE key='nas'").fetchone()["value"]
        assert n_missing == 0 and nas["ok"] is False
    finally:
        os.rename(moved, NAS)
    st = scan_once()
    assert st["nas_ok"] is True
    with db.conn() as c:
        assert c.execute("SELECT value FROM system_state WHERE key='nas'").fetchone()["value"]["ok"] is True
    acc.actual = "outage scan: nas_ok=False, 0 recordings marked MISSING; after reconnect nas_ok=True"


def test_deleted_file_becomes_missing_only_when_nas_reachable(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "missing_scans_before_missing", 2)
    (NAS / "growing/gone.mxf").write_bytes(b"x" * 100)
    scan_once()
    os.remove(NAS / "growing/gone.mxf")
    scan_once()
    assert state_of("gone.mxf")["state"] != "MISSING"
    scan_once()
    assert state_of("gone.mxf")["state"] == "MISSING"
