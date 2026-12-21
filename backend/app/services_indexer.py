"""NAS recording indexer: stable-file detection with logged reasons. Opens files for READING only.

A file is COMPLETE only when ALL hold:
  * its size and mtime have been unchanged for stable_seconds as observed by the indexer's OWN clock
    (immune to NAS clock skew), or a successor chunk exists and early_close_seconds has elapsed;
  * ffprobe returns valid streams and duration;
  * the last seconds decode without errors.
Every accept / hold / reject decision is written to recording_events.
"""
import json
import os
import re
import time
from datetime import datetime, timezone
from fractions import Fraction

from . import db
from .config import get_settings
from .media import probe as P
from .media import timecode as T
from . import services_jobs as jobs
from . import services_metrics as metrics
from .services_storage import nas_listing_ok


def _event(c, rec_id, kind, detail):
    c.execute("INSERT INTO recording_events(recording_id, kind, detail) VALUES (%s,%s,%s)", (rec_id, kind, detail[:500]))


def series_key(rel_path, regex):
    if regex:
        m = re.search(regex, os.path.basename(rel_path))
        if m and "series" in m.groupdict():
            return m.group("series")
    return os.path.dirname(rel_path) or "."


def index_cutoff(s=None):
    """Start of the oldest day that stays in the index (midnight in the configured time zone), or None when the window is off."""
    from datetime import time as dtime, timedelta
    from zoneinfo import ZoneInfo
    s = s or get_settings()
    if s.index_keep_days <= 0:
        return None
    try:
        tz = ZoneInfo(s.timezone)
    except Exception:
        tz = None
    day = datetime.now(tz).date() - timedelta(days=s.index_keep_days - 1)
    return datetime.combine(day, dtime.min, tzinfo=tz).astimezone(timezone.utc) if tz else datetime.combine(day, dtime.min).astimezone(timezone.utc)


def list_files():
    s = get_settings()
    root = str(s.nas_root)
    out = []
    if s.nas_recursive:
        for dp, _, fns in os.walk(root):
            for fn in fns:
                if fn.lower().endswith(s.extensions):
                    out.append(os.path.join(dp, fn))
    else:
        for fn in os.listdir(root):
            if fn.lower().endswith(s.extensions):
                out.append(os.path.join(root, fn))
    return out


def _is_being_recorded(s, st):
    """MANUAL mode with manual_track_live: a file modified within the last stable_seconds is being written now, so it is followed (the Live screen
    and instant clips need it). It gets no automatic preview. Finished files are left alone until selected."""
    import time
    return bool(s.manual_track_live) and (time.time() - st.st_mtime) < s.stable_seconds + 2 * s.scan_interval_s


def _set_state(c, rec, state, reasons, kind=None):
    c.execute("UPDATE recordings SET state=%s, state_reasons=%s, updated_at=now() WHERE id=%s",
              (state, json.dumps(reasons), rec["id"]))
    if kind and (rec["state"] != state or json.loads(json.dumps(rec["state_reasons"])) != reasons):
        _event(c, rec["id"], kind, "%s: %s" % (state, "; ".join(reasons)))


def validate_and_accept(c, rec, path):
    """Run the expensive checks. Returns new state."""
    s = get_settings()
    reasons = []
    try:
        info = P.probe(path)
    except P.ProbeError as e:
        return _reject(c, rec, "INVALID", ["ffprobe failed: %s" % e])
    v = info["video"]
    if not v:
        return _reject(c, rec, "INVALID", ["no video stream"])
    if not info["duration"] or info["duration"] <= 0:
        return _reject(c, rec, "INVALID", ["no valid duration"])
    fps = Fraction(v["fps"])
    if fps <= 0:
        return _reject(c, rec, "INVALID", ["invalid frame rate %s" % v["fps"]])
    bad, detail = P.tail_decode_errors(path)
    if bad:
        return _reject(c, rec, "INCOMPLETE_SUSPECT", ["tail decode errors: %s" % detail[:200]])
    interlaced = P.detect_interlaced(path, info["duration"], v["field_order"])
    n_est = int(round(info["duration"] * float(fps)))
    tc_frames = None
    if info["start_tc"]:
        try:
            tc_frames = T.tc_to_frames(info["start_tc"], fps, info["tc_drop"])
        except ValueError as e:
            reasons.append("timecode unusable (%s): treated as having no timecode" % e)
            info["start_tc"] = None
    c.execute(
        "UPDATE recordings SET state='COMPLETE', state_reasons=%s, duration_s=%s, fps_num=%s, fps_den=%s, "
        "n_frames=%s, n_frames_source='container', width=%s, height=%s, codec=%s, interlaced=%s, sar=%s, "
        "start_tc=%s, tc_drop=%s, tc_start_frames=%s, audio=%s, info=%s, validation_attempts=0, "
        "next_validation_at=NULL, updated_at=now() WHERE id=%s",
        (json.dumps(reasons + ["stable %ss, ffprobe valid, duration %.1fs, tail decodes cleanly" %
                                (s.stable_seconds, info["duration"])]),
         info["duration"], fps.numerator, fps.denominator, n_est, v["width"], v["height"], v["codec"],
         interlaced, v["sar"], info["start_tc"], info["tc_drop"], tc_frames, json.dumps(info["audio"]),
         json.dumps(info), rec["id"]))
    _event(c, rec["id"], "ACCEPTED", "complete: %s %sx%s %s fps, %s, duration %.1fs%s" % (
        v["codec"], v["width"], v["height"], v["fps"], "interlaced" if interlaced else "progressive",
        info["duration"], ", start TC " + info["start_tc"] if info["start_tc"] else ", no timecode"))
    # Only recent recordings get a preview automatically. Older ones are built on demand when an editor opens them
    # (so a first scan of a big NAS archive does not queue days of FFmpeg work in front of the file somebody needs now).
    age_days = (datetime.now(timezone.utc) - rec["recorded_at"]).total_seconds() / 86400 if rec.get("recorded_at") else 0
    auto = s.proxy_auto_days >= 0 and (s.proxy_auto_days == 0 or age_days <= s.proxy_auto_days)   # -1: never automatic, only when somebody opens the recording
    if s.manual_mode:
        auto = bool(rec.get("pinned"))          # MANUAL mode: a preview is built by itself only for files an editor selected
    if auto:
        # newest recordings first: lower number runs first, and every day of age adds 20 (never reaching the editor-request priority of 50)
        prio = 100 + min(int(age_days * 20), 99)
        if s.manual_mode:
            prio = 60 + min(int(age_days * 20), 39)     # picked by hand: before the automatic ones (100+), after an editor who is waiting (50)
        jobs.enqueue(c, "proxy", {"recording_id": rec["id"]}, priority=prio, dedupe_key="proxy:%d" % rec["id"])
        c.execute("UPDATE recordings SET proxy_status='queued' WHERE id=%s AND proxy_status='none'", (rec["id"],))
    return "COMPLETE"


def _reject(c, rec, state, reasons):
    s = get_settings()
    attempts = rec["validation_attempts"] + 1
    nxt = None if attempts >= s.validation_max_attempts else s.validation_retry_s * min(attempts, 10)
    c.execute("UPDATE recordings SET state=%s, state_reasons=%s, validation_attempts=%s, "
              "next_validation_at = CASE WHEN %s::int IS NULL THEN NULL ELSE now() + make_interval(secs => %s::int) END, "
              "updated_at=now() WHERE id=%s", (state, json.dumps(reasons), attempts, nxt, nxt, rec["id"]))
    _event(c, rec["id"], "REJECTED", "%s: %s (attempt %d%s)" % (state, "; ".join(reasons), attempts,
                                                                 "" if nxt else ", giving up until the file changes"))
    return state


def scan_once():
    """One pass over the NAS. Never writes to the NAS. Returns stats."""
    s = get_settings()
    stats = {"seen": 0, "new": 0, "changed": 0, "accepted": 0, "rejected": 0, "missing": 0, "nas_ok": True}
    ok, err = nas_listing_ok()
    with db.conn() as c:
        c.execute("INSERT INTO system_state(key, value) VALUES ('nas', %s) ON CONFLICT (key) DO UPDATE "
                  "SET value=EXCLUDED.value, updated_at=now()",
                  (json.dumps({"ok": ok, "error": err, "checked_at": datetime.now(timezone.utc).isoformat()}),))
    if not ok:
        stats["nas_ok"] = False
        return stats                 # NAS outage: do NOT mark anything missing
    try:
        files = list_files()
    except OSError:
        stats["nas_ok"] = False
        return stats
    root = str(s.nas_root)
    seen_paths = set()
    cutoff = index_cutoff(s)
    for path in files:
        try:
            st = os.stat(path)
        except OSError:
            continue
        rel = os.path.relpath(path, root).replace("\\", "/")
        seen_paths.add(rel)
        stats["seen"] += 1
        with db.conn() as c:
            rec = c.execute("SELECT * FROM recordings WHERE rel_path=%s FOR UPDATE", (rel,)).fetchone()
            now = datetime.now(timezone.utc)
            mtime_ns = st.st_mtime_ns
            if rec is None:
                if s.manual_mode and not _is_being_recorded(s, st):
                    continue                  # MANUAL mode: a finished file is indexed only when an editor selects it (Recordings page, right pane)
                if cutoff and datetime.fromtimestamp(st.st_mtime, timezone.utc) < cutoff:
                    continue                  # older than the index window: only added when an editor pulls it in by hand
                r = c.execute(
                    "INSERT INTO recordings(rel_path, filename, series_key, size_bytes, mtime_ns, state, state_reasons, "
                    "recorded_at, last_scan_at) VALUES (%s,%s,%s,%s,%s,'UNSTABLE',%s,%s,now()) RETURNING *",
                    (rel, os.path.basename(rel), series_key(rel, s.series_regex), st.st_size, mtime_ns,
                     json.dumps(["first seen; waiting for stability"]),
                     datetime.fromtimestamp(st.st_mtime, timezone.utc))).fetchone()
                _event(c, r["id"], "HELD", "first seen (%d bytes); holding until unchanged for %ds" % (st.st_size, s.stable_seconds))
                metrics.index_started(c, r["id"], r["generation"], rel, os.path.basename(rel), st.st_size)       # Metrics tab: INDEX START
                stats["new"] += 1
                continue
            c.execute("UPDATE recordings SET last_scan_at=now(), missing_scans=0 WHERE id=%s", (rec["id"],))
            if rec["state"] == "MISSING":
                _event(c, rec["id"], "REAPPEARED", "file is visible on the NAS again")
            if st.st_size != rec["size_bytes"] or mtime_ns != rec["mtime_ns"]:
                was = rec["state"]
                c.execute("UPDATE recordings SET size_bytes=%s, mtime_ns=%s, generation=generation+1, state='UNSTABLE', "
                          "state_reasons=%s, last_change_seen_at=now(), validation_attempts=0, next_validation_at=NULL, "
                          "recorded_at=%s, proxy_status='none', proxy_path=NULL, proxy_error=NULL, updated_at=now() WHERE id=%s",
                          (st.st_size, mtime_ns, json.dumps(["size/mtime changed; holding until stable again"]),
                           datetime.fromtimestamp(st.st_mtime, timezone.utc), rec["id"]))
                _event(c, rec["id"], "CHANGED", "size/mtime changed while %s (%d -> %d bytes); generation bumped%s" % (
                    was, rec["size_bytes"], st.st_size, "; ORIGINAL WAS MODIFIED AFTER ACCEPTANCE" if was == "COMPLETE" else ""))
                stats["changed"] += 1
                metrics.index_changed(c, rec["id"], rec["generation"] + 1, rel, rec["filename"], st.st_size)
                _drop_proxy(rec)
                continue
            if rec["state"] == "COMPLETE":
                continue
            stable_for = (now - rec["last_change_seen_at"]).total_seconds()
            early = s.early_close_seconds > 0 and stable_for >= s.early_close_seconds and _has_successor(c, rec)
            if stable_for < s.stable_seconds and not early:
                reasons = ["unchanged for %.0fs of %ds required" % (stable_for, s.stable_seconds)]
                if rec["state"] == "UNSTABLE" and rec["state_reasons"] != reasons:
                    c.execute("UPDATE recordings SET state_reasons=%s WHERE id=%s", (json.dumps(reasons), rec["id"]))
                continue
            if rec["state"] in ("INVALID", "INCOMPLETE_SUSPECT"):
                if rec["next_validation_at"] is None or rec["next_validation_at"] > now:
                    continue
            t_chk = time.monotonic()
            outcome = validate_and_accept(c, rec, path)
            metrics.index_checked(c, rec["id"], outcome, time.monotonic() - t_chk)       # Metrics tab: checks done = INDEX END
            if outcome == "COMPLETE":
                stats["accepted"] += 1
            else:
                stats["rejected"] += 1
    with db.conn() as c:
        rows = c.execute("SELECT id, rel_path, state, missing_scans FROM recordings WHERE state <> 'MISSING'").fetchall()
        for r in rows:
            if r["rel_path"] not in seen_paths:
                n = r["missing_scans"] + 1
                if n >= s.missing_scans_before_missing:
                    c.execute("UPDATE recordings SET state='MISSING', state_reasons=%s, missing_scans=%s, updated_at=now() WHERE id=%s",
                              (json.dumps(["file no longer visible on the NAS"]), n, r["id"]))
                    _event(c, r["id"], "MISSING", "not found in %d consecutive scans (NAS reachable)" % n)
                    stats["missing"] += 1
                else:
                    c.execute("UPDATE recordings SET missing_scans=%s WHERE id=%s", (n, r["id"]))
    return stats


def _has_successor(c, rec):
    r = c.execute("SELECT 1 FROM recordings WHERE series_key=%s AND id<>%s AND mtime_ns > %s LIMIT 1",
                  (rec["series_key"], rec["id"], rec["mtime_ns"])).fetchone()
    return bool(r)


def _drop_proxy(rec):
    p = rec.get("proxy_path")
    if p:
        try:
            os.remove(p)
        except OSError:
            pass
