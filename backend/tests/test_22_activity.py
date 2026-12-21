"""Preview activity log (what is being made now / what is done) and the manual-mode rules that need no database."""
import os
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app import activity_log as AL
from app import services_indexer as IDX
from app.config import Settings


@pytest.fixture
def log(tmp_path, monkeypatch):
    fake = SimpleNamespace(activity_log=tmp_path / "logs" / "proxy_activity.log", activity_log_max_mb=5)
    monkeypatch.setattr(AL, "get_settings", lambda: fake)
    AL._jobs.clear()
    return fake


class FakeDB:
    def conn(self):
        import contextlib

        class C:
            def execute(self, *a):
                return SimpleNamespace(fetchone=lambda: {"filename": "281126_TPK.mxf"})
        return contextlib.nullcontext(C())


def test_running_then_done(log):
    ctx = AL.begin({"id": 7, "type": "proxy", "payload": {"recording_id": 45}}, FakeDB())
    st = AL.status(log.activity_log)
    assert [x["file"] for x in st["now"]] == ["281126_TPK.mxf"] and st["now"][0]["pct"] == 0 and st["recent"] == []
    AL.progress(7, 0.04); AL.progress(7, 0.31); AL.progress(7, 0.33); AL.progress(7, 0.9)
    assert AL.status(log.activity_log)["now"][0]["pct"] == 90
    assert open(log.activity_log).read().count("PROGRESS") == 2         # only when it crosses the next 10 % (31 and 90; 4 and 33 are skipped)
    AL.end(ctx, "DONE", frames=89000, method="parallel x8")
    st = AL.status(log.activity_log)
    assert st["now"] == [] and st["recent"][0]["event"] == "DONE" and st["recent"][0]["file"] == "281126_TPK.mxf" and st["done_today"] == 1
    assert "frames=89000" in open(log.activity_log).read()


def test_other_job_types_are_not_logged(log):
    assert AL.begin({"id": 1, "type": "export", "payload": {}}, FakeDB()) is None and not log.activity_log.exists()


def test_failed_and_cancelled_are_listed_newest_first(log):
    for i, ev in enumerate(["DONE", "FAIL", "CANCEL"]):
        c = AL.begin({"id": 10 + i, "type": "proxy", "payload": {"recording_id": i}}, FakeDB())
        AL.end(c, ev, error="disk full" if ev == "FAIL" else None)
    st = AL.status(log.activity_log)
    assert [r["event"] for r in st["recent"]] == ["CANCEL", "FAIL", "DONE"] and st["done_today"] == 1 and "disk full" in open(log.activity_log).read()


def test_worker_restart_marks_unfinished_work_as_interrupted(log):
    AL.begin({"id": 1, "type": "proxy", "payload": {"recording_id": 1}}, FakeDB())
    AL.write("WORKER_START", pid=1)
    st = AL.status(log.activity_log)
    assert st["now"] == [] and st["recent"][0]["event"] == "INTERRUPTED"


def test_work_older_than_six_hours_is_not_shown_as_running(log):
    old = (datetime.now().astimezone() - timedelta(hours=7)).isoformat(timespec="seconds")
    log.activity_log.parent.mkdir(parents=True)
    log.activity_log.write_text("%s | START | job=3 | rec=9 | file=old.mxf | kind=full\n" % old)
    st = AL.status(log.activity_log)
    assert st["now"] == [] and st["recent"][0]["event"] == "INTERRUPTED"


def test_odd_characters_cannot_break_the_format(log):
    AL.write("START", job=5, rec=1, file="a | b\nc.mxf", kind="full")
    e = AL.parse_line(open(log.activity_log).read().splitlines()[0])
    assert e["file"] == "a / b c.mxf" and e["job"] == "5"


def test_log_rotates_and_missing_log_is_empty(log):
    log.activity_log_max_mb = 0.0001
    for i in range(30):
        AL.write("PROGRESS", job=1, pct=i)
    assert os.path.exists(str(log.activity_log) + ".1") and log.activity_log.stat().st_size < 400
    log.activity_log = log.activity_log.parent / "nothing.log"
    assert AL.status(log.activity_log) == {"now": [], "recent": [], "done_today": 0, "log_file": str(log.activity_log)}


def test_mode_setting_and_live_tracking_rule():
    assert not Settings(index_proxy_mode="auto").manual_mode and Settings(index_proxy_mode=" Manual ").manual_mode and not Settings().manual_mode
    s = SimpleNamespace(manual_track_live=True, stable_seconds=60, scan_interval_s=10)
    now = time.time()
    assert IDX._is_being_recorded(s, SimpleNamespace(st_mtime=now - 30))             # written a moment ago: being recorded
    assert not IDX._is_being_recorded(s, SimpleNamespace(st_mtime=now - 3600))       # finished earlier: leave it until selected
    s.manual_track_live = False
    assert not IDX._is_being_recorded(s, SimpleNamespace(st_mtime=now - 30))
