"""PostgreSQL-backed job queue (FOR UPDATE SKIP LOCKED), duplicate prevention, retries, crash recovery."""
import json

from .config import get_settings


def enqueue(c, type_, payload, priority=100, dedupe_key=None, created_by=None, max_attempts=3, run_after=None):
    """Returns (job_id, created). If an ACTIVE job with the same dedupe_key exists, returns it (created=False)."""
    row = c.execute(
        "INSERT INTO jobs(type, payload, priority, dedupe_key, created_by, max_attempts, run_after) "
        "VALUES (%s,%s,%s,%s,%s,%s, COALESCE(%s, now())) "
        "ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND state IN ('queued','running') DO NOTHING "
        "RETURNING id", (type_, json.dumps(payload), priority, dedupe_key, created_by, max_attempts, run_after)).fetchone()
    if row:
        return row["id"], True
    ex = c.execute("SELECT id FROM jobs WHERE dedupe_key=%s AND state IN ('queued','running')", (dedupe_key,)).fetchone()
    return ex["id"], False


LONG_RUNNING = ["livepreview"]      # follow a growing file for as long as it grows: they get their own worker threads


def claim(c, worker_id, only=None, chunks_only=False):
    """only=None: any job EXCEPT long-running ones. only=[types]: just those types (the dedicated live-preview threads).
    chunks_only=True: just preview windows (the dedicated preview threads), so a window never waits behind a running full preview."""
    cond = "type = ANY(%s)" if only else "NOT (type = ANY(%s))"
    if chunks_only:
        cond += " AND type = 'proxy' AND payload->>'chunk_id' IS NOT NULL"
    return c.execute(
        "UPDATE jobs SET state='running', locked_by=%s, locked_at=now(), heartbeat_at=now(), "
        "started_at=COALESCE(started_at, now()), attempts=attempts+1, progress=0 "
        "WHERE id = (SELECT id FROM jobs WHERE state='queued' AND run_after <= now() AND NOT cancel_requested AND " + cond + " "
        "            ORDER BY priority, id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *", (worker_id, only or LONG_RUNNING)).fetchone()


def heartbeat(c, job_id, progress=None):
    if progress is None:
        c.execute("UPDATE jobs SET heartbeat_at=now() WHERE id=%s AND state='running'", (job_id,))
    else:
        c.execute("UPDATE jobs SET heartbeat_at=now(), progress=%s WHERE id=%s AND state='running'",
                  (max(0.0, min(1.0, float(progress))), job_id))


def is_cancel_requested(c, job_id):
    r = c.execute("SELECT cancel_requested FROM jobs WHERE id=%s", (job_id,)).fetchone()
    return bool(r and r["cancel_requested"])


def succeed(c, job_id, result=None):
    c.execute("UPDATE jobs SET state='succeeded', progress=1, result=%s, error=NULL, finished_at=now(), "
              "locked_by=NULL WHERE id=%s", (json.dumps(result or {}), job_id))


def fail(c, job_id, error, retryable):
    s = get_settings()
    j = c.execute("SELECT attempts, max_attempts FROM jobs WHERE id=%s", (job_id,)).fetchone()
    if retryable and j["attempts"] < j["max_attempts"]:
        c.execute("UPDATE jobs SET state='queued', error=%s, locked_by=NULL, "
                  "run_after = now() + make_interval(secs => %s) WHERE id=%s",
                  (error[:1000], s.job_retry_backoff_s * j["attempts"], job_id))
        return "requeued"
    c.execute("UPDATE jobs SET state='failed', error=%s, finished_at=now(), locked_by=NULL WHERE id=%s",
              (error[:1000], job_id))
    return "failed"


def defer(c, job_id, seconds, error):
    """Put a running job back in the queue for later WITHOUT consuming an attempt (quota / rate limit / switch off)."""
    c.execute("UPDATE jobs SET state='queued', attempts=GREATEST(attempts-1,0), error=%s, locked_by=NULL, run_after=now() + make_interval(secs => %s) WHERE id=%s",
              (error[:500], float(seconds), job_id))


def mark_cancelled(c, job_id):
    c.execute("UPDATE jobs SET state='cancelled', finished_at=now(), locked_by=NULL WHERE id=%s", (job_id,))


def cancel(c, job_id):
    j = c.execute("SELECT state FROM jobs WHERE id=%s FOR UPDATE", (job_id,)).fetchone()
    if not j:
        return None
    if j["state"] == "queued":
        mark_cancelled(c, job_id)
        return "cancelled"
    if j["state"] == "running":
        c.execute("UPDATE jobs SET cancel_requested=true WHERE id=%s", (job_id,))
        return "cancelling"
    return j["state"]


def retry(c, job_id):
    r = c.execute("UPDATE jobs SET state='queued', attempts=0, error=NULL, cancel_requested=false, progress=0, "
                  "run_after=now(), finished_at=NULL, locked_by=NULL WHERE id=%s AND state IN ('failed','cancelled') "
                  "RETURNING id", (job_id,)).fetchone()
    return bool(r)


def requeue_stale(c, lease_s, only_worker_prefix=None):
    """Recover jobs whose worker died. Returns number of jobs touched."""
    q = ("SELECT id, attempts, max_attempts FROM jobs WHERE state='running' AND "
         "(heartbeat_at IS NULL OR heartbeat_at < now() - make_interval(secs => %s))")
    args = [lease_s]
    if only_worker_prefix:
        q = ("SELECT id, attempts, max_attempts FROM jobs WHERE state='running' AND locked_by LIKE %s")
        args = [only_worker_prefix + "%"]
    rows = c.execute(q + " FOR UPDATE SKIP LOCKED", args).fetchall()
    for r in rows:
        if r["attempts"] >= r["max_attempts"]:
            c.execute("UPDATE jobs SET state='failed', error='worker lost; attempts exhausted', finished_at=now(), "
                      "locked_by=NULL WHERE id=%s", (r["id"],))
        else:
            c.execute("UPDATE jobs SET state='queued', error='worker lost; job recovered', locked_by=NULL, "
                      "run_after=now() WHERE id=%s", (r["id"],))
    return len(rows)
