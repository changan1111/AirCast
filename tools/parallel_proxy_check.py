#!/usr/bin/env python3
"""Check the parallel preview build on YOUR recording before you switch it on.

Builds the preview twice from one file (read-only on the original): the normal single-process way and the parallel way, then compares them
frame by frame. Run it from the backend folder (or inside the API/worker container) so the AirCast code can be imported:

    python ../tools/parallel_proxy_check.py "Z:\\path\\recording.mxf" --workers 8

It prints: build times, frame counts, the lowest picture similarity (PSNR) over all frames, and the lowest around each join.
PASS means: same number of frames, and no frame is shifted (a one-frame shift against moving video drops similarity far below 35 dB).
Then set AIRCAST_PROXY_PARALLEL_WORKERS=<workers>.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from app.config import get_settings                                    # noqa: E402
from app.media import clipper, parproxy as PP, probe as P              # noqa: E402
from app.media.ffrun import ffmpeg_version_major_minor, run_ffmpeg     # noqa: E402


def info_of(path):
    i = P.probe(path)
    v = i["video"]
    il = P.detect_interlaced(path, i["duration"], v.get("field_order"))
    return {"video": {"fps": v["fps"], "width": v["width"], "height": v["height"], "sar": v["sar"], "codec": v["codec"]}, "audio": i["audio"], "interlaced": il}, i


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--keep", action="store_true", help="keep the two preview files")
    a = ap.parse_args()
    s = get_settings()
    info, i = info_of(a.file)
    fps = float(Fraction(info["video"]["fps"]))        # "30000/1001"
    ver = ffmpeg_version_major_minor(s.ffmpeg)
    tmp = tempfile.mkdtemp(prefix="parcheck_")
    n = int(round((i["duration"] or 0) * fps))
    print("file: %.0f s, ~%d frames, %s, interlaced=%s" % (i["duration"], n, info["video"]["codec"], info["interlaced"]))
    seq, par = os.path.join(tmp, "seq.mp4"), os.path.join(tmp, "par.mp4")
    cmd = clipper.build_proxy_cmd(s.ffmpeg, ver, a.file, seq, info, s.proxy_height, s.proxy_crf, s.audio_mode, preset=s.proxy_preset,
                                  audio_kbps=s.proxy_audio_kbps, audio_ch=s.proxy_audio_channels, lowres=s.proxy_lowres)
    t = time.time(); r1 = run_ffmpeg(cmd, n); t1 = time.time() - t
    print("single process: %d frames in %.0f s (%.1fx real time)" % (r1.frames, t1, i["duration"] / t1))
    t = time.time()
    r2 = PP.build(s.ffmpeg, s.ffprobe, ver, a.file, par, info, r1.frames, tmp, "check", a.workers, s.proxy_height, s.proxy_crf, s.proxy_preset, s.audio_mode,
                  s.proxy_audio_kbps, s.proxy_audio_channels, s.proxy_lowres, log=print)
    t2 = time.time() - t
    if r2 is None:
        print("FAIL: the parallel build declined (see the message above). Keep AIRCAST_PROXY_PARALLEL_WORKERS=1.")
        return 1
    print("parallel x%d:    %d frames in %.0f s (%.1fx real time), %.1fx faster than single" % (a.workers, r2.frames, t2, i["duration"] / t2, t1 / t2))
    log = os.path.join(tmp, "psnr.log")
    subprocess.run([s.ffmpeg, "-hide_banner", "-v", "error", "-i", seq, "-i", par, "-lavfi", "psnr=stats_file=" + log, "-f", "null", "-"], check=True)
    vals = [(int(m.group(1)), 100.0 if m.group(2) == "inf" else float(m.group(2))) for m in re.finditer(r"n:(\d+).*?psnr_avg:(\S+)", open(log).read())]
    low = min(vals, key=lambda x: x[1])
    print("frames compared: %d, lowest similarity %.1f dB at frame %d" % (len(vals), low[1], low[0]))
    for a0, _ in PP.split(r1.frames, fps, a.workers)[1:]:
        w = [v for k, v in vals if abs(k - a0) <= 12]
        print("  join at frame %d: lowest %.1f dB" % (a0, min(w) if w else -1))
    ok = r1.frames == r2.frames and low[1] > 35
    print("PASS: same frame count, no shifted frames. Set AIRCAST_PROXY_PARALLEL_WORKERS=%d." % a.workers if ok else "FAIL: keep AIRCAST_PROXY_PARALLEL_WORKERS=1 and send me this output.")
    if a.keep:
        print("files kept in", tmp)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
