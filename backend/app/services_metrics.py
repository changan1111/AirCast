"""Index and preview (proxy) timings for the Metrics tab.

INDEX  one row per recording (per file generation) in index_metrics:
         index_started_at  the indexer first saw the file
         check_started_at  the file had settled and the ffprobe / tail-decode checks began
         index_ended_at    the checks finished (accepted or rejected)
PROXY  one row per preview run in proxy_metrics (retries are separate rows):
         queued_at -> started_at -> ended_at, size of the preview file, frames, method

Everything here is best effort: a problem writing a number must NEVER stop indexing or a preview, so every write runs inside its own
savepoint and any error is only logged. The tables have no foreign key to recordings, so the numbers outlive the index window.
"""
import csv
import io
import logging
import os
import time
from datetime import datetime, timedelta, timezone

from . import db
from .config import get_settings

log = logging.getLogger("aircast.metrics")


def _safe(c, sql, args=None):
    """Run one statement in a savepoint. Returns the cursor, or None if it failed (the surrounding transaction stays usable)."""
    try:
        with c.transaction():
            return c.execute(sql, args)
    except Exception:       # noqa: metrics must never break the work they describe
        log.exception("metrics write failed")
        return None


def _fsize(path):
    try:
        return os.path.getsize(path) if path else None
    except OSError:
        return None


# ------------------------------------------------------------------ index
def index_started(c, rec_id, generation, rel_path, filename, size_bytes):
    """A new file was seen (or pulled in by hand)."""
    _safe(c, "INSERT INTO index_metrics(recording_id, generation, rel_path, filename, original_size_bytes) VALUES (%s,%s,%s,%s,%s) "
             "ON CONFLICT (recording_id, generation) DO NOTHING", (rec_id, generation, rel_path, filename, size_bytes))


def index_changed(c, rec_id, new_generation, rel_path, filename, size_bytes):
    """The file's size or time changed. While indexing is still unfinished (a file that is still being recorded grows on every scan) the same row
    carries on, so one recording stays one row and its start time is the FIRST time it was seen. After a finished row, a change starts a new one."""
    cur = _safe(c, "UPDATE index_metrics SET generation=%s, original_size_bytes=%s WHERE id = "
                   "(SELECT id FROM index_metrics WHERE recording_id=%s AND status='waiting' ORDER BY generation DESC LIMIT 1) RETURNING id",
                (new_generation, size_bytes, rec_id))
    if cur is None or cur.fetchone() is None:
        index_started(c, rec_id, new_generation, rel_path, filename, size_bytes)


def index_checked(c, rec_id, state, took_s):
    """The checks of one file ran (took_s seconds). state is the result of validate_and_accept: COMPLETE or a rejection."""
    _safe(c, "INSERT INTO index_metrics(recording_id, generation, rel_path, filename, original_size_bytes, index_started_at) "
             "SELECT id, generation, rel_path, filename, size_bytes, COALESCE(last_change_seen_at, first_seen_at) FROM recordings WHERE id=%s "
             "ON CONFLICT (recording_id, generation) DO NOTHING", (rec_id,))       # a recording this feature has not seen yet
    ok = state == "COMPLETE"
    # clock_timestamp(), not now(): now() is the moment the transaction began, and the indexer's transaction for this file was open during the whole check
    _safe(c, "UPDATE index_metrics m SET check_started_at = COALESCE(m.check_started_at, clock_timestamp() - make_interval(secs => %s::float8)), "
             "index_ended_at = clock_timestamp(), check_took_s = COALESCE(m.check_took_s, 0) + %s::float8, check_attempts = m.check_attempts + 1, "
             "status = %s::text, reason = " + ("NULL" if ok else "left(r.state_reasons->>0, 300)") + ", "
             "duration_s = r.duration_s, n_frames = r.n_frames, codec = r.codec, width = r.width, height = r.height, original_size_bytes = r.size_bytes "
             "FROM recordings r WHERE r.id=%s AND m.recording_id = r.id AND m.generation = r.generation",
          (took_s, took_s, "indexed" if ok else "rejected", rec_id))


# ------------------------------------------------------------------ preview (proxy)
def proxy_begin(job, worker):
    """A preview job starts. Returns a context for proxy_end, or None (other kinds of job, or a problem)."""
    if job.get("type") != "proxy":
        return None
    try:
        pl = job.get("payload") or {}
        rid, cid = pl.get("recording_id"), pl.get("chunk_id")
        with db.conn() as c:
            rec = c.execute("SELECT filename, generation FROM recordings WHERE id=%s", (rid,)).fetchone()
            ch = c.execute("SELECT start_frame, n_frames FROM recording_chunks WHERE id=%s", (cid,)).fetchone() if cid else None
            row = c.execute(
                "INSERT INTO proxy_metrics(job_id, attempt, recording_id, generation, filename, kind, window_start_frame, window_frames, queued_at, priority, worker) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (job["id"], job.get("attempts") or 1, rid, rec["generation"] if rec else None, rec["filename"] if rec else "recording %s" % rid,
                 "window" if cid else "full", ch["start_frame"] if ch else None, ch["n_frames"] if ch else None,
                 job.get("run_after") or job.get("created_at"), job.get("priority"), worker)).fetchone()
        return {"id": row["id"], "t0": time.monotonic()}
    except Exception:       # noqa
        log.exception("metrics: could not record the start of preview job %s", job.get("id"))
        return None


def proxy_end(ctx, outcome, result=None, error=None):
    """The preview job ended. outcome: succeeded | failed | retry | cancelled | deferred."""
    if not ctx:
        return
    try:
        r = result if isinstance(result, dict) else {}
        if outcome == "succeeded" and r.get("skipped"):
            outcome = "skipped"                  # nothing was built (already ready, source changed ...): kept for the record, hidden from the table
        with db.conn() as c:
            c.execute("UPDATE proxy_metrics SET ended_at=now(), outcome=%s, took_s=%s, frames=%s, method=%s, proxy_size_bytes=%s, error=%s WHERE id=%s",
                      (outcome, round(time.monotonic() - ctx["t0"], 1), r.get("frames"), r.get("method"), r.get("proxy_bytes"),
                       (str(error)[:300] if error else None), ctx["id"]))
    except Exception:       # noqa
        log.exception("metrics: could not record the end of a preview job")


def proxy_interrupted(c, host):
    """Worker (re)start: runs this host left 'running' were cut off."""
    _safe(c, "UPDATE proxy_metrics SET outcome='interrupted', ended_at=now() WHERE outcome='running' AND worker LIKE %s", (host + "-%",))


def backfill_sizes(c, limit=200):
    """Previews that were built before this feature existed have no size yet: read it from the file (a few at a time)."""
    rows = c.execute("SELECT m.id, r.proxy_path FROM proxy_metrics m JOIN recordings r ON r.id = m.recording_id AND r.generation = m.generation "
                     "WHERE m.backfilled AND m.kind='full' AND m.proxy_size_bytes IS NULL AND r.proxy_status='ready' AND r.proxy_path IS NOT NULL "
                     "ORDER BY m.id DESC LIMIT %s", (limit,)).fetchall()
    for r in rows:
        n = _fsize(r["proxy_path"])
        if n:
            _safe(c, "UPDATE proxy_metrics SET proxy_size_bytes=%s WHERE id=%s", (n, r["id"]))


def purge(c, keep_days):
    if keep_days and keep_days > 0:
        _safe(c, "DELETE FROM index_metrics WHERE index_started_at < now() - make_interval(days => %s)", (int(keep_days),))
        _safe(c, "DELETE FROM proxy_metrics WHERE started_at < now() - make_interval(days => %s)", (int(keep_days),))


# ------------------------------------------------------------------ reading
FROM = (
    "FROM index_metrics i "
    "LEFT JOIN LATERAL (SELECT * FROM proxy_metrics p WHERE p.recording_id = i.recording_id AND p.generation = i.generation AND p.kind = 'full' "
    "                   AND p.outcome NOT IN ('skipped','deferred') ORDER BY (p.outcome = 'succeeded') DESC, p.started_at DESC LIMIT 1) p ON true "
    "LEFT JOIN LATERAL (SELECT count(*) AS n, COALESCE(sum(w.proxy_size_bytes), 0) AS bytes, COALESCE(sum(w.took_s), 0) AS took FROM proxy_metrics w "
    "                   WHERE w.recording_id = i.recording_id AND w.generation = i.generation AND w.kind = 'window' AND w.outcome = 'succeeded') w ON true "
)


def _where(q, days, view):
    where, args = [], {}
    if days and days > 0:
        where.append("(i.index_started_at >= %(since)s OR p.started_at >= %(since)s)")
        args["since"] = datetime.now(timezone.utc) - timedelta(days=days)
    q = (q or "").strip()
    if q:
        where.append("i.filename ILIKE %(like)s")
        args["like"] = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    if view == "problems":
        where.append("(i.status = 'rejected' OR p.outcome IN ('failed','interrupted','retry'))")
    elif view == "no_preview":
        where.append("(i.status = 'indexed' AND p.id IS NULL)")
    elif view == "running":
        where.append("(p.outcome = 'running' OR i.status = 'waiting')")
    return ("WHERE " + " AND ".join(where)) if where else "", args


def _secs(a, b):
    """Seconds between two moments, or None. Never negative (database and worker clocks may differ by a moment)."""
    return max(0.0, (b - a).total_seconds()) if a and b else None


def _row(r):
    dur, took, size, osize = r["duration_s"], r["proxy_took_s"], r["proxy_size_bytes"], r["original_size_bytes"]
    r["index_took_s"] = _secs(r["index_started_at"], r["index_ended_at"])
    r["settle_s"] = _secs(r["index_started_at"], r["check_started_at"])            # waiting for the file to stop changing
    r["proxy_wait_s"] = _secs(r["proxy_queued_at"], r["proxy_started_at"])          # waiting in the queue
    r["after_index_s"] = _secs(r["index_ended_at"], r["proxy_started_at"])          # from indexed to the preview starting
    r["ready_after_s"] = _secs(r["index_started_at"], r["proxy_ended_at"]) if r["proxy_outcome"] == "succeeded" else None   # first seen -> preview ready
    r["speed_x"] = round(dur / took, 1) if dur and took and r["proxy_outcome"] == "succeeded" else None                      # x real time
    r["size_pct"] = round(100.0 * size / osize, 1) if size and osize else None
    return r


def list_rows(c, q="", days=7, view="all", limit=50, offset=0):
    where, args = _where(q, days, view)
    total = c.execute("SELECT count(*) AS n " + FROM + where, args).fetchone()["n"]
    rows = c.execute(
        "SELECT i.id, i.recording_id, i.generation, i.filename, i.rel_path, i.original_size_bytes, i.duration_s, i.n_frames, i.codec, i.width, i.height, "
        "i.index_started_at, i.check_started_at, i.index_ended_at, i.check_took_s, i.check_attempts, i.status AS index_status, i.reason AS index_reason, "
        "i.backfilled AS index_backfilled, "
        "p.queued_at AS proxy_queued_at, p.started_at AS proxy_started_at, p.ended_at AS proxy_ended_at, p.took_s AS proxy_took_s, "
        "p.outcome AS proxy_outcome, p.frames AS proxy_frames, p.method AS proxy_method, p.proxy_size_bytes, p.error AS proxy_error, "
        "p.attempt AS proxy_attempt, p.id AS proxy_id, "
        "w.n AS window_count, w.bytes AS window_bytes, w.took AS window_took_s "
        + FROM + where +
        " ORDER BY GREATEST(i.index_started_at, COALESCE(p.started_at, i.index_started_at)) DESC, i.id DESC LIMIT %(limit)s OFFSET %(offset)s",
        dict(args, limit=limit, offset=offset)).fetchall()
    return total, [_row(dict(r)) for r in rows]


def _tz():
    from zoneinfo import ZoneInfo
    try:
        ZoneInfo(get_settings().timezone)
        return get_settings().timezone
    except Exception:       # noqa
        return "UTC"


def summary(c, days=7):
    """Totals, per-day figures and per-method speed for the chosen period."""
    since = datetime.now(timezone.utc) - timedelta(days=days) if days and days > 0 else datetime(2000, 1, 1, tzinfo=timezone.utc)
    tz = _tz()
    pct = lambda col, p: "percentile_cont(%s) WITHIN GROUP (ORDER BY %s)" % (p, col)       # noqa: E731
    idx = c.execute(
        "SELECT count(*) AS n, count(*) FILTER (WHERE status='indexed') AS indexed, count(*) FILTER (WHERE status='rejected') AS rejected, "
        "COALESCE(sum(original_size_bytes) FILTER (WHERE status='indexed'), 0) AS original_bytes, "
        "avg(EXTRACT(EPOCH FROM (index_ended_at - index_started_at))) FILTER (WHERE status='indexed') AS avg_index_s, "
        + pct("EXTRACT(EPOCH FROM (index_ended_at - index_started_at))", 0.95) + " FILTER (WHERE status='indexed') AS p95_index_s, "
        "avg(EXTRACT(EPOCH FROM (check_started_at - index_started_at))) FILTER (WHERE status='indexed') AS avg_settle_s, "
        "avg(check_took_s) FILTER (WHERE status='indexed') AS avg_check_s "
        "FROM index_metrics WHERE index_started_at >= %s", (since,)).fetchone()
    px = c.execute(
        "SELECT count(*) FILTER (WHERE outcome='succeeded') AS built, count(*) FILTER (WHERE outcome IN ('failed','interrupted')) AS failed, "
        "count(*) FILTER (WHERE outcome='retry') AS retried, count(*) FILTER (WHERE outcome='running') AS running, "
        "COALESCE(sum(proxy_size_bytes) FILTER (WHERE outcome='succeeded'), 0) AS proxy_bytes, "
        "avg(took_s) FILTER (WHERE outcome='succeeded') AS avg_took_s, " + pct("took_s", 0.95) + " FILTER (WHERE outcome='succeeded') AS p95_took_s, "
        "avg(EXTRACT(EPOCH FROM (started_at - queued_at))) FILTER (WHERE queued_at IS NOT NULL AND outcome <> 'skipped') AS avg_wait_s, "
        + pct("EXTRACT(EPOCH FROM (started_at - queued_at))", 0.95) + " FILTER (WHERE queued_at IS NOT NULL AND outcome <> 'skipped') AS p95_wait_s "
        "FROM proxy_metrics WHERE kind='full' AND started_at >= %s", (since,)).fetchone()
    # size ratio and speed only from full previews whose original size and length are known
    ratio = c.execute(
        "SELECT sum(p.proxy_size_bytes)::float8 / NULLIF(sum(i.original_size_bytes), 0) AS ratio, "
        "sum(i.duration_s) / NULLIF(sum(p.took_s), 0) AS speed_x "
        "FROM proxy_metrics p JOIN index_metrics i ON i.recording_id = p.recording_id AND i.generation = p.generation "
        "WHERE p.kind='full' AND p.outcome='succeeded' AND p.proxy_size_bytes IS NOT NULL AND p.started_at >= %s", (since,)).fetchone()
    per_day = c.execute(
        "SELECT d.day, COALESCE(i.n, 0) AS recordings, COALESCE(i.bytes, 0) AS original_bytes, i.avg_index_s, "
        "COALESCE(p.n, 0) AS previews, COALESCE(p.bytes, 0) AS proxy_bytes, p.avg_wait_s, p.avg_took_s, COALESCE(p.failed, 0) AS failed FROM "
        "(SELECT generate_series(date_trunc('day', %(since)s::timestamptz AT TIME ZONE %(tz)s::text), date_trunc('day', now() AT TIME ZONE %(tz)s::text), interval '1 day')::date AS day) d "
        "LEFT JOIN (SELECT (index_started_at AT TIME ZONE %(tz)s::text)::date AS day, count(*) AS n, sum(original_size_bytes) AS bytes, "
        "           avg(EXTRACT(EPOCH FROM (index_ended_at - index_started_at))) FILTER (WHERE status='indexed') AS avg_index_s "
        "           FROM index_metrics WHERE index_started_at >= %(since)s GROUP BY 1) i ON i.day = d.day "
        "LEFT JOIN (SELECT (started_at AT TIME ZONE %(tz)s::text)::date AS day, count(*) FILTER (WHERE outcome='succeeded') AS n, "
        "           sum(proxy_size_bytes) FILTER (WHERE outcome='succeeded') AS bytes, "
        "           avg(EXTRACT(EPOCH FROM (started_at - queued_at))) FILTER (WHERE queued_at IS NOT NULL AND outcome <> 'skipped') AS avg_wait_s, "
        "           avg(took_s) FILTER (WHERE outcome='succeeded') AS avg_took_s, count(*) FILTER (WHERE outcome IN ('failed','interrupted')) AS failed "
        "           FROM proxy_metrics WHERE kind='full' AND started_at >= %(since)s GROUP BY 1) p ON p.day = d.day ORDER BY d.day DESC",
        {"since": since, "tz": tz}).fetchall()
    by_method = c.execute(
        "SELECT COALESCE(p.method, 'unknown') AS method, count(*) AS n, avg(p.took_s) AS avg_took_s, "
        "sum(i.duration_s) / NULLIF(sum(p.took_s), 0) AS speed_x "
        "FROM proxy_metrics p LEFT JOIN index_metrics i ON i.recording_id = p.recording_id AND i.generation = p.generation "
        "WHERE p.kind='full' AND p.outcome='succeeded' AND p.started_at >= %s GROUP BY 1 ORDER BY n DESC", (since,)).fetchall()
    return {"days": days, "timezone": tz, "index": idx, "proxy": px, "size_ratio": ratio["ratio"], "speed_x": ratio["speed_x"],
            "per_day": [dict(r, day=r["day"].isoformat()) for r in per_day], "by_method": by_method}


CSV_COLUMNS = [
    ("filename", "Recording"), ("original_size_bytes", "Original size (bytes)"), ("duration_s", "Duration (s)"),
    ("index_started_at", "Index start"), ("check_started_at", "Checks start"), ("index_ended_at", "Index end"), ("index_took_s", "Index took (s)"),
    ("settle_s", "Waited for file to settle (s)"), ("check_took_s", "Checks took (s)"), ("index_status", "Index status"),
    ("proxy_queued_at", "Proxy ready to run"), ("proxy_started_at", "Proxy start"), ("proxy_ended_at", "Proxy end"), ("proxy_wait_s", "Proxy waited in queue (s)"),
    ("proxy_took_s", "Proxy took (s)"), ("speed_x", "Proxy speed (x real time)"), ("proxy_size_bytes", "Proxy size (bytes)"), ("size_pct", "Proxy size (% of original)"),
    ("proxy_method", "Proxy method"), ("proxy_outcome", "Proxy status"), ("ready_after_s", "First seen to preview ready (s)"),
    ("window_count", "Window previews"), ("window_bytes", "Window previews size (bytes)"),
]


def csv_text(rows):
    """All rows as CSV with ISO times, for a spreadsheet."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([h for _, h in CSV_COLUMNS])
    for r in rows:
        w.writerow([(r[k].isoformat(timespec="seconds") if hasattr(r.get(k), "isoformat") else ("" if r.get(k) is None else r.get(k))) for k, _ in CSV_COLUMNS])
    return out.getvalue()
