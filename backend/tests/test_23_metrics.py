"""Metrics tab: index start/end, preview start/end, original and preview size, search, summary, CSV. Needs PostgreSQL like the other tests.
The session fixture has already scanned the test NAS twice and built the previews, so real rows exist."""
import time

from app import db
from app import services_metrics as M

from .conftest import drain_jobs, login


def _rows(**kw):
    with db.conn() as c:
        return M.list_rows(c, **kw)


def test_index_rows_have_start_end_and_original_size():
    total, rows = _rows(days=7)
    assert total >= 1
    done = [r for r in rows if r["index_status"] == "indexed"]
    assert done, "at least one recording was indexed by the fixture"
    for r in done:
        assert r["original_size_bytes"] and r["original_size_bytes"] > 0
        assert r["index_started_at"] and r["index_ended_at"] and r["index_ended_at"] >= r["index_started_at"]
        assert r["check_started_at"] and r["index_started_at"] <= r["check_started_at"] <= r["index_ended_at"]
        assert r["index_took_s"] is not None and r["index_took_s"] >= 0 and r["duration_s"]


def test_a_rejected_file_is_listed_with_its_reason():
    total, rows = _rows(view="problems", days=7)
    bad = [r for r in rows if r["index_status"] == "rejected"]
    assert bad and all(r["index_reason"] for r in bad)        # the truncated copy made by the fixture


def test_full_preview_has_start_end_wait_and_sizes():
    drain_jobs()
    _, rows = _rows(days=7, per=200)
    built = [r for r in rows if r["proxy_outcome"] == "succeeded"]
    assert built, "the fixture builds previews"
    for r in built:
        assert r["proxy_started_at"] and r["proxy_ended_at"] and r["proxy_ended_at"] >= r["proxy_started_at"]
        assert r["proxy_wait_s"] is not None and r["proxy_wait_s"] >= 0
        assert r["proxy_size_bytes"] and r["proxy_size_bytes"] > 0 and r["size_pct"] and r["size_pct"] > 0
        assert r["proxy_took_s"] is not None and r["proxy_frames"]
        assert r["ready_after_s"] is not None and r["ready_after_s"] >= r["index_took_s"]


def test_search_by_file_name_is_case_insensitive_and_literal():
    _, rows = _rows(days=7, per=200)
    name = rows[0]["filename"]
    _, hit = _rows(q=name[:5].upper(), days=7, per=200)
    assert any(r["filename"] == name for r in hit)
    total, none = _rows(q="no-such-file-xyz", days=7)
    assert total == 0 and none == []
    total, pct = _rows(q="%", days=7)            # a percent sign is text to find, not "match everything"
    assert total == sum(1 for r in rows if "%" in r["filename"])


def test_a_changed_unfinished_file_stays_one_row():
    with db.conn() as c:
        rid = c.execute("INSERT INTO recordings(rel_path, filename, series_key, size_bytes, mtime_ns, state, state_reasons) "
                        "VALUES ('metrics/grow.mxf','grow.mxf','metrics',10,1,'UNSTABLE','[]') RETURNING id").fetchone()["id"]
        M.index_started(c, rid, 1, "metrics/grow.mxf", "grow.mxf", 10)
        for gen, size in ((2, 20), (3, 30), (4, 40)):                 # the file grows on every scan
            M.index_changed(c, rid, gen, "metrics/grow.mxf", "grow.mxf", size)
        rows = c.execute("SELECT generation, original_size_bytes, status FROM index_metrics WHERE recording_id=%s", (rid,)).fetchall()
        assert len(rows) == 1 and rows[0]["generation"] == 4 and rows[0]["original_size_bytes"] == 40 and rows[0]["status"] == "waiting"
        c.execute("UPDATE index_metrics SET status='indexed', index_ended_at=now() WHERE recording_id=%s", (rid,))
        M.index_changed(c, rid, 5, "metrics/grow.mxf", "grow.mxf", 50)         # after a finished row a change starts a new one
        assert c.execute("SELECT count(*) AS n FROM index_metrics WHERE recording_id=%s", (rid,)).fetchone()["n"] == 2
        c.execute("DELETE FROM index_metrics WHERE recording_id=%s", (rid,))
        c.execute("DELETE FROM recordings WHERE id=%s", (rid,))


def test_numbers_survive_the_index_window():
    with db.conn() as c:
        rid = c.execute("INSERT INTO recordings(rel_path, filename, series_key, size_bytes, mtime_ns, state, state_reasons) "
                        "VALUES ('metrics/old.mxf','old.mxf','metrics',10,1,'COMPLETE','[]') RETURNING id").fetchone()["id"]
        M.index_started(c, rid, 1, "metrics/old.mxf", "old.mxf", 10)
        c.execute("DELETE FROM recordings WHERE id=%s", (rid,))               # what the 3-day index window does
        assert c.execute("SELECT count(*) AS n FROM index_metrics WHERE recording_id=%s", (rid,)).fetchone()["n"] == 1
        M.purge(c, 0)                                                          # 0 = keep forever
        assert c.execute("SELECT count(*) AS n FROM index_metrics WHERE recording_id=%s", (rid,)).fetchone()["n"] == 1
        c.execute("UPDATE index_metrics SET index_started_at = now() - interval '40 days' WHERE recording_id=%s", (rid,))
        M.purge(c, 30)
        assert c.execute("SELECT count(*) AS n FROM index_metrics WHERE recording_id=%s", (rid,)).fetchone()["n"] == 0


def test_a_metrics_failure_never_breaks_the_caller():
    with db.conn() as c:
        assert M._safe(c, "SELECT * FROM table_that_does_not_exist") is None
        assert c.execute("SELECT 1 AS x").fetchone()["x"] == 1               # the transaction is still usable (savepoint)


def test_api_list_summary_and_csv(client):
    login(client, "ed1")
    j = client.get("/api/metrics?days=7&q=").json()
    assert j["total"] >= 1 and {"filename", "original_size_bytes", "index_started_at", "index_ended_at", "proxy_started_at", "proxy_ended_at", "proxy_size_bytes"} <= set(j["items"][0])
    s = client.get("/api/metrics/summary?days=7").json()
    assert s["index"]["indexed"] >= 1 and len(s["per_day"]) >= 1 and "p95_took_s" in s["proxy"]
    csv_ = client.get("/api/metrics/export.csv?days=7")
    assert csv_.status_code == 200 and csv_.text.splitlines()[0].startswith("Recording,Original size (bytes)") and len(csv_.text.splitlines()) > 1
    assert client.get("/api/metrics?view=bogus").status_code == 422
    client.headers.pop("X-CSRF-Token", None)
    client.cookies.clear()
    assert client.get("/api/metrics").status_code == 401
