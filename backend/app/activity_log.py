"""One plain-text log of preview (proxy) work: which file is being made NOW and which are DONE. The worker writes it, the API reads it for the screen.

One line per event, fields separated by ' | ':
    2026-12-21T10:15:03+05:30 | START | job=812 | rec=45 | file=281126_TPK.mxf | kind=full
    2026-12-21T10:15:23+05:30 | PROGRESS | job=812 | pct=30
    2026-12-21T10:16:01+05:30 | DONE | job=812 | rec=45 | file=281126_TPK.mxf | kind=full | took=58s | frames=89000 | method=parallel
Events: WORKER_START, START, PROGRESS (every 10 %), DONE, FAIL, CANCEL, RETRY, DEFER.
A START with no end is "being made now", unless a WORKER_START came after it (the worker restarted: that work was interrupted) or it is older than 6 hours.
Never raises: a problem with the log must not stop a preview. Rotates to proxy_activity.log.1 at activity_log_max_mb.
"""
import os
import threading
import time
from datetime import datetime

from .config import get_settings

_lock = threading.Lock()
_jobs = {}                         # job id -> {"next": next pct to log, "t0": start time, ...}
END = ("DONE", "FAIL", "CANCEL", "RETRY", "DEFER")
STALE_S = 6 * 3600
TAIL_BYTES = 600_000


def _clean(v):
    return str(v).replace("|", "/").replace("\r", " ").replace("\n", " ").strip()[:300]


def _stamp(t=None):
    return (datetime.fromtimestamp(t).astimezone() if t else datetime.now().astimezone()).isoformat(timespec="seconds")


def write(event, **fields):
    try:
        s = get_settings()
        p = s.activity_log
        line = " | ".join([_stamp(), event] + ["%s=%s" % (k, _clean(v)) for k, v in fields.items() if v is not None]) + "\n"
        with _lock:
            p.parent.mkdir(parents=True, exist_ok=True)
            try:
                if s.activity_log_max_mb > 0 and p.stat().st_size > s.activity_log_max_mb * 1024 * 1024:
                    os.replace(str(p), str(p) + ".1")
            except OSError:
                pass
            with open(str(p), "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:       # noqa: a log must never break the work it describes
        pass


def begin(job, db):
    """Called when a preview job starts. Returns a context for end(), or None for other kinds of job."""
    if job.get("type") != "proxy":
        return None
    pl = job.get("payload") or {}
    rid = pl.get("recording_id")
    name = None
    try:
        with db.conn() as c:
            r = c.execute("SELECT filename FROM recordings WHERE id=%s", (rid,)).fetchone()
            name = r["filename"] if r else None
    except Exception:       # noqa
        pass
    ctx = {"job": job["id"], "rec": rid, "file": name or ("recording %s" % rid), "kind": "window" if pl.get("chunk_id") else "full", "t0": time.time(), "next": 10}
    with _lock:
        _jobs[job["id"]] = ctx
    write("START", job=ctx["job"], rec=rid, file=ctx["file"], kind=ctx["kind"])
    return ctx


def progress(job_id, frac):
    ctx = _jobs.get(job_id)
    if not ctx or frac is None:
        return
    pct = int(max(0.0, min(1.0, float(frac))) * 100)
    if pct >= ctx["next"]:
        ctx["next"] = (pct // 10 + 1) * 10
        write("PROGRESS", job=job_id, pct=pct)


def end(ctx, event, **fields):
    if not ctx:
        return
    with _lock:
        _jobs.pop(ctx["job"], None)
    write(event, job=ctx["job"], rec=ctx["rec"], file=ctx["file"], kind=ctx["kind"], took="%ds" % round(time.time() - ctx["t0"]), **fields)


def parse_line(line):
    parts = [x.strip() for x in line.rstrip("\n").split(" | ")]
    if len(parts) < 2 or not parts[1]:
        return None
    d = {"ts": parts[0], "event": parts[1]}
    for kv in parts[2:]:
        if "=" in kv:
            k, v = kv.split("=", 1)
            d[k] = v
    return d


def _tail(path):
    try:
        size = os.stat(str(path)).st_size
        with open(str(path), "rb") as f:
            f.seek(max(0, size - TAIL_BYTES))
            raw = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    lines = raw.split("\n")
    return lines[1:] if size > TAIL_BYTES else lines          # the first line may be cut in half


def _secs(ts, now):
    try:
        return max(0, int((now - datetime.fromisoformat(ts)).total_seconds()))
    except ValueError:
        return 0


def status(path, now=None, limit=40):
    """What the screen shows: {"now": [files being made], "recent": [newest first], "done_today": n, "log_file": path}."""
    now = now or datetime.now().astimezone()
    open_, recent, boots = {}, [], 0

    def interrupted(e):
        recent.append({"ts": e["ts"], "event": "INTERRUPTED", "file": e.get("file"), "kind": e.get("kind"), "rec": e.get("rec"), "job": e.get("job")})
    for ln in _tail(path):
        e = parse_line(ln)
        if not e:
            continue
        ev, job = e["event"], e.get("job")
        if ev == "WORKER_START":
            for o in open_.values():
                interrupted(o)
            open_.clear()
            boots += 1
        elif ev == "START" and job:
            open_[job] = dict(e, pct=0)
        elif ev == "PROGRESS" and job in open_:
            try:
                open_[job]["pct"] = int(e.get("pct", 0))
            except ValueError:
                pass
        elif ev in END:
            if job in open_:
                open_.pop(job)
            recent.append(e)
    live = []
    for o in open_.values():
        age = _secs(o["ts"], now)
        if age > STALE_S:
            interrupted(o)
        else:
            live.append({"job": o.get("job"), "rec": o.get("rec"), "file": o.get("file"), "kind": o.get("kind"), "started": o["ts"], "running_s": age, "pct": o.get("pct", 0)})
    recent.reverse()
    today = now.date().isoformat()
    return {"now": live, "recent": recent[:limit], "done_today": sum(1 for r in recent if r["event"] == "DONE" and r["ts"][:10] == today), "log_file": str(path)}
