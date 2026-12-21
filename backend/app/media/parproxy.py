"""Parallel preview (proxy) build: several FFmpeg processes each make one part of the recording, the parts are joined, and the audio is
encoded once. Same picture and frame count as the single-process build; just faster on a machine with spare cores.

Frame accuracy (why this is safe to use):
  * Every part is cut with the SAME validated method as clips and exports (clipper.plan_segment): seek a few frames BEFORE the part's first
    frame, then trim by frame COUNT in the filter graph. A rounded seek time can therefore not shift the part by a frame.
  * Every part except the last must come out with EXACTLY the number of frames asked for; the joined file must have exactly the sum of the parts.
    Anything else returns None and the caller builds the proxy the old single-process way.
  * Parts carry uncompressed audio (PCM) cut by sample count; AAC is encoded once on the joined file, so there are no audio gaps at joins.
Needs temp disk for the PCM audio (about 0.2 MB per second of video)."""
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from . import clipper
from .ffrun import FFResult, run_ffmpeg
from .livepreview import count_frames

MIN_PART_S = 60            # no part shorter than this (a short recording is built in one piece)
OPEN_END = 10 ** 7         # 'to the end of the file' for the last part


def worth_it(n_frames, fps, workers):
    return bool(n_frames) and bool(fps) and int(workers) > 1 and n_frames / float(fps) >= 2 * MIN_PART_S


def split(n_frames, fps, workers):
    """[(first_frame, n_frames_or_None)]: equal parts in whole frames; the last one runs to the end of the file (None)."""
    k = max(1, min(int(workers), int(n_frames / float(fps) // MIN_PART_S)))
    size = -(-int(n_frames) // k)
    return [(i * size, size if i < k - 1 else None) for i in range(k) if i * size < n_frames]


def part_cmd(ffmpeg, ffver, src, out, info, a, n, height, crf, preset, audio_mode, sr=48000, lowres=0):
    """One part: frames [a, a+n) (n None = to the end) as H.264 + PCM in Matroska."""
    fps = Fraction(info["video"]["fps"])
    gop = max(1, int(round(float(fps))))
    seg = {"info": info, "in_frame": int(a), "n_frames": int(n if n is not None else OPEN_END)}
    pl = clipper.plan_segment(0, seg, "native", audio_mode, sr, 0.5)
    vf = ["scale=trunc(iw*%d/%d/2)*2:ih,setsar=1" % (Fraction(info["video"].get("sar") or "1").numerator, Fraction(info["video"].get("sar") or "1").denominator)] \
        if Fraction(info["video"].get("sar") or "1") != 1 else []
    vf += ["scale=-2:%d:flags=bicubic" % height, "format=yuv420p"]
    graph = pl["v"] + ";[v0]%s[v]" % ",".join(vf)
    if pl["a"]:
        graph += ";" + pl["a"]
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y"]
    if int(lowres or 0) == 1 and (info["video"].get("codec") or "").lower() == "mpeg2video":
        cmd += ["-lowres", "1"]
    cmd += ["-ss", "%.6f" % float(pl["target"]), "-i", str(src), "-filter_complex", graph, "-map", "[v]"]
    if pl["a"]:
        cmd += ["-map", "[a0]"]
    cmd += clipper.fps_mode_args(ffver)
    cmd += ["-c:v", "libx264", "-preset", preset if preset in clipper.PROXY_PRESETS else "veryfast", "-crf", str(crf), "-profile:v", "high", "-level:v", "4.0",
            "-pix_fmt", "yuv420p", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-bf", "2"]
    if pl["a"]:
        cmd += ["-c:a", "pcm_s16le", "-ar", str(sr)]
    return cmd + ["-f", "matroska", str(out)]


def join_cmd(ffmpeg, parts_list, out_mp4, has_audio, audio_kbps=128, audio_ch=2, sr=48000):
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-f", "concat", "-safe", "0", "-i", str(parts_list), "-map", "0:v:0", "-c:v", "copy"]
    if has_audio:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "%dk" % max(24, min(int(audio_kbps), 192)), "-ar", str(sr), "-ac", "1" if int(audio_ch) == 1 else "2"]
    return cmd + ["-movflags", "+faststart", "-write_tmcd", "0", "-f", "mp4", str(out_mp4)]


def build(ffmpeg, ffprobe, ffver, src, out, info, n_total, tmp_dir, tag, workers, height, crf, preset, audio_mode,
          audio_kbps=128, audio_ch=2, lowres=0, on_progress=None, should_cancel=None, log=None, nice=0):
    """Returns an FFResult (frames = frames in the joined file; cancelled=True if cancelled) or None when it could not be done
    exactly: the caller then falls back to the single-process build."""
    t0 = time.time()
    fps = Fraction(info["video"]["fps"])
    ranges = split(n_total, fps, workers)
    if len(ranges) < 2:
        return None
    work = Path(tmp_dir) / ("par_%s" % tag)
    shutil.rmtree(str(work), ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    abort, lock = threading.Event(), threading.Lock()
    prog = [0.0] * len(ranges)
    wts = [float(n if n is not None else max(1, n_total - a)) for a, n in ranges]
    got = [None] * len(ranges)

    def cancelled():
        return abort.is_set() or bool(should_cancel and should_cancel())

    def one(k):
        a, n = ranges[k]
        out_k = work / ("part_%02d.mkv" % k)
        cmd = part_cmd(ffmpeg, ffver, src, out_k, info, a, n, height, crf, preset, audio_mode, lowres=lowres)

        def cb(f):
            with lock:
                prog[k] = f
                tot = sum(p * w for p, w in zip(prog, wts)) / sum(wts)
            if on_progress:
                on_progress(min(0.98, tot))
        r = run_ffmpeg(cmd, int(wts[k]), cb, cancelled, nice=nice)
        got[k] = (r, out_k)
        if r.rc != 0 or r.cancelled or (n is not None and r.frames != n):
            abort.set()                                  # one part is wrong: stop the others, the caller builds it the safe way
        return r

    try:
        with ThreadPoolExecutor(len(ranges)) as ex:
            list(ex.map(one, range(len(ranges))))
        if should_cancel and should_cancel():
            return FFResult(0, "", 0, True, time.time() - t0)
        for k, (a, n) in enumerate(ranges):
            r = got[k][0] if got[k] else None
            if r is None or r.rc != 0 or r.cancelled or r.frames <= 0 or (n is not None and r.frames != n):
                if log:
                    log("parallel proxy: part %d (frames from %d) came out with %s frames, expected %s; using the single-process build" % (k, a, getattr(r, "frames", None), n))
                return None
        total = sum(g[0].frames for g in got)
        lst = work / "parts.txt"
        lst.write_text("".join("file '%s'\n" % str(g[1]).replace("'", "'\\''") for g in got))
        tmp_out = work / "joined.mp4"
        has_audio = bool(info.get("audio"))
        jr = subprocess.run([str(c) for c in join_cmd(ffmpeg, lst, tmp_out, has_audio, audio_kbps, audio_ch)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, timeout=3600)
        if jr.returncode != 0 or not tmp_out.exists():
            if log:
                log("parallel proxy: joining failed: %s" % (jr.stderr.decode("utf-8", "replace").strip().splitlines() or [""])[-1][:200])
            return None
        if count_frames(ffprobe, tmp_out) != total:
            if log:
                log("parallel proxy: the joined file has a different frame count than its parts; using the single-process build")
            return None
        os.replace(str(tmp_out), str(out))
        return FFResult(0, "", total, False, time.time() - t0)
    finally:
        shutil.rmtree(str(work), ignore_errors=True)
