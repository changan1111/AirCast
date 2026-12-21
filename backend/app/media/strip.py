"""Thumbnail strip: one small picture every few seconds across a whole recording, so an editor can SEE the recording at once and click
the scene they want, before any video preview exists.

Pictures are taken straight from the NAS original (read-only) with a fast key-frame seek (-noaccurate_seek), several at a time. They are
for FINDING a scene only: a tile is the key frame nearest its time, not an exact frame. Frame-exact work (marking In/Out, exports) still
happens on the preview and the original, exactly as before.

Files: <thumbs_dir>/strip/<rid>-g<generation>/<i>.jpg and meta.json (written last: its presence means 'finished').
No database. Safe to delete at any time: it is rebuilt when somebody opens the recording."""
import json
import math
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .ffrun import lowered

MAX_TILES = 150          # at most this many pictures per recording
MIN_INTERVAL_S = 5       # at most one picture per this many seconds
TILE_H = 90              # picture height (width follows the shape of the video)
WORKERS = 3              # ffmpeg processes at once for one recording
MAX_BUILDS = 2           # recordings being built at once, whole server

_lock = threading.Lock()
_limits = {"max": 3, "nice": 10}
_slots = threading.BoundedSemaphore(3)       # FFmpeg processes at once for strip + waveform + skim TOGETHER (NAS read load and CPU)
YIELD_POLL_S, YIELD_MAX_S = 2.0, 900.0


def configure(max_ffmpeg=3, nice=10):
    """Called by the API with the settings. Safe to call often; the limit is rebuilt only when it changes."""
    global _slots
    with _lock:
        if int(max_ffmpeg) != _limits["max"]:
            _slots = threading.BoundedSemaphore(max(1, int(max_ffmpeg)))
        _limits["max"], _limits["nice"] = max(1, int(max_ffmpeg)), int(nice)


def _wait_turn(yield_to):
    """Stay out of the way while a preview window is waiting or being made (yield_to() is True)."""
    t0 = time.time()
    while yield_to and time.time() - t0 < YIELD_MAX_S:
        try:
            if not yield_to():
                return
        except Exception:
            return
        time.sleep(YIELD_POLL_S)


def _run(cmd, yield_to=None, timeout=60):
    """One background FFmpeg: waits for its turn, takes one of the shared slots, runs at lower CPU priority. Returns the CompletedProcess or None."""
    _wait_turn(yield_to)
    with _slots:
        try:
            return subprocess.run([str(c) for c in cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=timeout,
                                  preexec_fn=lowered(_limits["nice"]))
        except (subprocess.SubprocessError, OSError):
            return None
_building = {}           # (rid, gen) -> {"done": n}
_gate = threading.Semaphore(MAX_BUILDS)


def plan(duration_s):
    """(interval_s, count). Tile i covers [i*interval, (i+1)*interval)."""
    if not duration_s or duration_s < 1:
        return 0, 0
    interval = max(MIN_INTERVAL_S, int(math.ceil(duration_s / MAX_TILES)))
    return interval, int((duration_s - 0.5) // interval) + 1


def tile_time(i, interval, duration_s):
    return max(0.0, min(i * interval + interval / 2.0, duration_s - 0.5))


def strip_dir(thumbs_dir, rid, gen):
    return Path(thumbs_dir) / "strip" / ("%d-g%d" % (rid, gen))


def tile_path(d, i):
    return Path(d) / ("%d.jpg" % int(i))


def read_meta(d):
    try:
        return json.loads((Path(d) / "meta.json").read_text())
    except (OSError, ValueError):
        return None


def finished_tiles(d):
    """Indices of the pictures that exist so far (temporary files excluded). The editor shows these while the rest is still being made."""
    try:
        return sorted(int(n[:-4]) for n in os.listdir(str(d)) if n.endswith(".jpg") and n[:-4].isdigit())
    except OSError:
        return []


def build_order(count):
    """Coarse to fine: spread-out pictures first (0, 8, 4, 2, 6, ...), so the whole recording is visible after a few seconds and then fills in."""
    seen, out, step = set(), [], 1
    while step * 2 < count:
        step *= 2
    while step >= 1:
        for i in range(0, count, step):
            if i not in seen:
                seen.add(i)
                out.append(i)
        step //= 2
    return out


def one_tile_cmd(ffmpeg, src, t, out):
    # input options first: key frames only, jump straight to the key frame before t, no decoding up to t
    return [ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-skip_frame", "nokey", "-noaccurate_seek", "-ss", "%.3f" % t,
            "-i", "file:" + str(src), "-an", "-sn", "-frames:v", "1",
            "-vf", "yadif=0:-1:0,scale=trunc(iw*sar/2)*2:ih,scale=-2:%d,setsar=1" % TILE_H, "-q:v", "5", str(out)]


def _make(ffmpeg, src, i, interval, duration_s, d, yield_to=None):
    out, tmp = tile_path(d, i), Path(d) / ("%d.tmp.jpg" % i)
    try:
        _run(one_tile_cmd(ffmpeg, src, tile_time(i, interval, duration_s), tmp), yield_to, 60)
        if tmp.exists() and tmp.stat().st_size > 0:
            os.replace(str(tmp), str(out))
            return True
    except OSError:
        pass
    try:
        tmp.unlink()
    except OSError:
        pass
    return False


def _build(ffmpeg, src, rid, gen, duration_s, thumbs_dir, yield_to=None):
    d = strip_dir(thumbs_dir, rid, gen)
    try:
        with _gate:
            interval, count = plan(duration_s)
            d.mkdir(parents=True, exist_ok=True)
            for old in (d.parent).glob("%d-g*" % rid):           # an older generation of this recording's file: no longer valid
                if old != d:
                    shutil.rmtree(str(old), ignore_errors=True)
            order = build_order(count)
            with ThreadPoolExecutor(WORKERS) as ex:
                ok = list(ex.map(lambda i: _make(ffmpeg, src, i, interval, duration_s, d, yield_to), order))
            meta = {"interval_s": interval, "count": count, "have": sorted(i for i, k in zip(order, ok) if k), "duration_s": duration_s, "tile_h": TILE_H}
            tmp = d / "meta.json.tmp"
            tmp.write_text(json.dumps(meta))
            os.replace(str(tmp), str(d / "meta.json"))
    finally:
        with _lock:
            _building.pop((rid, gen), None)


def status(ffmpeg, src, rid, gen, duration_s, thumbs_dir, yield_to=None):
    """Starts the build if nobody has, and says where it stands. Never blocks."""
    d = strip_dir(thumbs_dir, rid, gen)
    interval, count = plan(duration_s)
    meta = read_meta(d)
    if meta:
        touch(d)
        return {"status": "ready", "interval_s": meta["interval_s"], "count": meta["count"], "have": meta["have"], "tile_h": meta["tile_h"]}
    if count == 0:
        return {"status": "failed", "reason": "the length of this recording is not known"}
    with _lock:
        if (rid, gen) not in _building:
            _building[(rid, gen)] = {}
            threading.Thread(target=_build, args=(ffmpeg, src, rid, gen, duration_s, thumbs_dir, yield_to), daemon=True, name="strip-%d" % rid).start()
    have = finished_tiles(d)
    return {"status": "building", "interval_s": interval, "count": count, "done": len(have), "have": have, "tile_h": TILE_H}


# ------------------------------------------------------------------ waveform: loudness per second, to spot speech, silence and jingles
WAVE_BUCKET_S = 1
_wave_building = set()


def wave_file(d):
    return Path(d) / "wave.json"


def wave_cmd(ffmpeg, src):
    # first audio stream, mono, 8 kHz, one RMS level per second (printed as text, no big data through Python)
    return [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", "file:" + str(src), "-map", "0:a:0", "-vn", "-ac", "1",
            "-af", "aresample=8000,asetnsamples=n=%d:p=0,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-" % (8000 * WAVE_BUCKET_S),
            "-f", "null", "-"]


def level(text):
    """'-23.4' or '-inf' (dB) -> 0..255 (-60 dB and below = 0, 0 dB = 255)."""
    try:
        db = float(text)
    except ValueError:
        db = -60.0
    db = max(-60.0, min(0.0, db))
    return int(round((db + 60.0) / 60.0 * 255))


def _wave_build(ffmpeg, src, rid, gen, thumbs_dir, yield_to=None):
    d = strip_dir(thumbs_dir, rid, gen)
    try:
        with _gate:
            d.mkdir(parents=True, exist_ok=True)
            vals, rc = [], -1
            _wait_turn(yield_to)
            with _slots:
                try:
                    p = subprocess.Popen(wave_cmd(ffmpeg, src), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, universal_newlines=True,
                                         preexec_fn=lowered(_limits["nice"]))
                    for line in p.stdout:
                        if "RMS_level=" in line:
                            vals.append(level(line.split("=", 1)[1].strip()))
                    rc = p.wait()
                except OSError:
                    pass
            tmp = d / "wave.json.tmp"
            tmp.write_text(json.dumps({"bucket_s": WAVE_BUCKET_S, "values": vals, "ok": rc == 0 and bool(vals)}))
            os.replace(str(tmp), str(wave_file(d)))
    finally:
        with _lock:
            _wave_building.discard((rid, gen))


def wave_status(ffmpeg, src, rid, gen, thumbs_dir, yield_to=None):
    d = strip_dir(thumbs_dir, rid, gen)
    try:
        w = json.loads(wave_file(d).read_text())
        return {"status": "ready" if w.get("ok") else "none", "bucket_s": w["bucket_s"], "values": w["values"] if w.get("ok") else []}
    except (OSError, ValueError, KeyError):
        pass
    with _lock:
        if (rid, gen) not in _wave_building:
            _wave_building.add((rid, gen))
            threading.Thread(target=_wave_build, args=(ffmpeg, src, rid, gen, thumbs_dir, yield_to), daemon=True, name="wave-%d" % rid).start()
    return {"status": "building"}


# ------------------------------------------------------------------ skim proxy: tiny video-only preview for smooth scrubbing
# FOR LOOKING ONLY. It is cut by time ranges built in parallel and joined, so its timing can differ from the original by a fraction
# of a second. Nothing frame-exact (In/Out marks, exports) ever uses it.
SKIM_H = 160
SKIM_FPS = 10
SKIM_WORKERS = max(2, min(8, os.cpu_count() or 4))
_skim_gate = threading.Semaphore(1)       # one skim build at a time, whole server (it uses several cores)
_skim_building = {}                       # (rid, gen) -> {"done": n, "total": n}


def skim_file(d):
    return Path(d) / "skim.mp4"


def skim_ranges(duration_s, workers=SKIM_WORKERS):
    """[(start_s, length_s)], whole seconds, one per worker (very short files are not split)."""
    if not duration_s or duration_s < 1:
        return []
    n = max(1, min(int(workers), int(duration_s // 20) or 1))
    length = int(math.ceil(duration_s / n))
    return [(k * length, length) for k in range(n) if k * length < duration_s]


def skim_cmd(ffmpeg, src, start, length, out):
    return [ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-threads", "2", "-ss", str(int(start)), "-t", str(int(length)),
            "-i", "file:" + str(src), "-an", "-sn", "-map", "0:v:0",
            "-vf", "scale=trunc(iw*sar/2)*2:ih,scale=-2:%d,fps=%d,setsar=1" % (SKIM_H, SKIM_FPS),
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "fastdecode", "-crf", "32", "-pix_fmt", "yuv420p",
            "-g", str(SKIM_FPS), "-keyint_min", str(SKIM_FPS), "-sc_threshold", "0", "-bf", "0", "-movflags", "+faststart", str(out)]


def _skim_part(ffmpeg, src, k, start, length, d, prog, yield_to=None):
    out = Path(d) / ("skim_%02d.mp4" % k)
    r = _run(skim_cmd(ffmpeg, src, start, length, out), yield_to, 3600)
    ok = bool(r) and r.returncode == 0 and out.exists() and out.stat().st_size > 0
    prog["done"] += 1
    return out if ok else None


def _skim_build(ffmpeg, src, rid, gen, duration_s, thumbs_dir, yield_to=None):
    d = strip_dir(thumbs_dir, rid, gen)
    prog = _skim_building[(rid, gen)]
    parts = []
    try:
        with _skim_gate:
            d.mkdir(parents=True, exist_ok=True)
            ranges = skim_ranges(duration_s)
            prog["total"] = len(ranges)
            with ThreadPoolExecutor(max(1, len(ranges))) as ex:
                parts = list(ex.map(lambda a: _skim_part(ffmpeg, src, a[0], a[1][0], a[1][1], d, prog, yield_to), enumerate(ranges)))
            ok = bool(parts) and all(parts)
            if ok:
                lst = d / "skim_list.txt"
                lst.write_text("".join("file '%s'\n" % str(p).replace("'", "'\\''") for p in parts))
                tmp = d / "skim.tmp.mp4"
                r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                                    "-movflags", "+faststart", str(tmp)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=600)
                ok = r.returncode == 0 and tmp.exists()
                if ok:
                    os.replace(str(tmp), str(skim_file(d)))
            (d / "skim.json").write_text(json.dumps({"ok": ok, "duration_s": duration_s, "fps": SKIM_FPS, "h": SKIM_H}))
    finally:
        for p in parts:
            try:
                if p:
                    p.unlink()
            except OSError:
                pass
        with _lock:
            _skim_building.pop((rid, gen), None)


def skim_status(ffmpeg, src, rid, gen, duration_s, thumbs_dir, yield_to=None):
    d = strip_dir(thumbs_dir, rid, gen)
    try:
        m = json.loads((d / "skim.json").read_text())
        if m.get("ok") and skim_file(d).is_file():
            touch(d)
            return {"status": "ready", "duration_s": m["duration_s"], "bytes": skim_file(d).stat().st_size}
        if not m.get("ok"):
            return {"status": "failed"}
    except (OSError, ValueError):
        pass
    if not duration_s or duration_s < 1:
        return {"status": "failed"}
    with _lock:
        if (rid, gen) not in _skim_building:
            _skim_building[(rid, gen)] = {"done": 0, "total": len(skim_ranges(duration_s))}
            threading.Thread(target=_skim_build, args=(ffmpeg, src, rid, gen, duration_s, thumbs_dir, yield_to), daemon=True, name="skim-%d" % rid).start()
        p = dict(_skim_building.get((rid, gen)) or {"done": 0, "total": 0})
    return {"status": "building", "done": p["done"], "total": p["total"]}


# ------------------------------------------------------------------ keeping the cache tidy
def touch(d):
    """Mark the folder as used now (expire() deletes folders nobody has used for a while)."""
    try:
        os.utime(str(d), None)
    except OSError:
        pass


def expire(thumbs_dir, keep_days, now=None, live_ids=None):
    """Delete strip/waveform/skim folders not used for keep_days (they are rebuilt when somebody opens the recording), and folders of
    recordings that no longer exist (live_ids = set of recording ids that do; None = do not check). Folders being built are never deleted.
    Returns how many were deleted."""
    root = Path(thumbs_dir) / "strip"
    if keep_days <= 0 or not root.is_dir():
        return 0
    now = time.time() if now is None else now
    with _lock:
        busy = set(_building) | set(_skim_building) | set(_wave_building)
    n = 0
    for d in root.iterdir():
        try:
            rid, gen = d.name.split("-g")
            rid, gen = int(rid), int(gen)
        except ValueError:
            continue
        if (rid, gen) in busy or not d.is_dir():
            continue
        gone = live_ids is not None and rid not in live_ids
        try:
            old = now - d.stat().st_mtime > keep_days * 86400
        except OSError:
            continue
        if gone or old:
            shutil.rmtree(str(d), ignore_errors=True)
            n += 1
    return n
