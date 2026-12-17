#!/usr/bin/env python3
"""Generate small SYNTHETIC interlaced MXF files (test pattern + noise audio) for development and tests.

  python tools/make_synthetic_samples.py --out ./synthetic
Layout:  chunks/chunk_a.mxf, chunk_b.mxf (continuous), chunk_c_after_gap.mxf (missing time before it)
         misc/syn_1080i2997_df.mxf (29.97 drop-frame), misc/audio_only.mxf (unsupported: no video)
         long/long_1080i25.mxf (40 s, for crash-recovery tests)
Requires ffmpeg on PATH (or --ffmpeg).
"""
import argparse
import os
import subprocess
import sys


def make(ffmpeg, out, rate, seconds, tc, seed):
    src_rate = "50" if rate == "25" else "60000/1001"
    out_fps = "25" if rate == "25" else "30000/1001"
    cmd = [ffmpeg, "-hide_banner", "-y", "-loglevel", "error",
           "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=%s" % src_rate,
           "-f", "lavfi", "-i", "anoisesrc=color=pink:sample_rate=48000:amplitude=0.3:seed=%d" % seed,
           "-f", "lavfi", "-i", "anoisesrc=color=brown:sample_rate=48000:amplitude=0.3:seed=%d" % (seed * 2),
           "-t", str(seconds), "-vf", "interlace=scan=tff,format=yuv422p", "-r", out_fps,
           "-c:v", "mpeg2video", "-b:v", "50M", "-minrate", "50M", "-maxrate", "50M", "-bufsize", "36408333",
           "-g", "12", "-bf", "2", "-flags", "+ildct+ilme", "-top", "1",
           "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:a", "pcm_s16le", "-ar", "48000",
           "-metadata:s:v:0", "timecode=%s" % tc, "-f", "mxf", out]
    r = subprocess.run(cmd, stderr=subprocess.PIPE)
    if r.returncode != 0:
        sys.exit("ffmpeg failed for %s:\n%s" % (out, r.stderr.decode()[-1500:]))


def make_audio_only(ffmpeg, out, seconds=5):
    cmd = [ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
           "anoisesrc=color=pink:sample_rate=48000:amplitude=0.3:seed=9", "-t", str(seconds),
           "-c:a", "pcm_s16le", "-ar", "48000", "-f", "mxf", out]
    if subprocess.run(cmd, stderr=subprocess.PIPE).returncode != 0:
        open(out, "wb").write(b"\x06\x0e+4" + b"\0" * 2000)     # fallback: not a real MXF


def tc_add(tc, frames, fps=25):
    h, m, s, f = [int(x) for x in tc.split(":")]
    n = ((h * 60 + m) * 60 + s) * fps + f + frames
    return "%02d:%02d:%02d:%02d" % (n // (fps * 3600), (n // (fps * 60)) % 60, (n // fps) % 60, n % fps)


def make_all(out, seconds=8, long_seconds=40, ffmpeg="ffmpeg"):
    for d in ("chunks", "misc", "long"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    make(ffmpeg, os.path.join(out, "chunks/chunk_a.mxf"), "25", seconds, "11:00:00:00", 11)
    make(ffmpeg, os.path.join(out, "chunks/chunk_b.mxf"), "25", seconds, tc_add("11:00:00:00", seconds * 25), 12)
    make(ffmpeg, os.path.join(out, "chunks/chunk_c_after_gap.mxf"), "25", seconds, "11:30:00:00", 13)
    make(ffmpeg, os.path.join(out, "misc/syn_1080i2997_df.mxf"), "2997", seconds, "10:00:00;00", 14)
    make_audio_only(ffmpeg, os.path.join(out, "misc/audio_only.mxf"))
    make(ffmpeg, os.path.join(out, "long/long_1080i25.mxf"), "25", long_seconds, "12:00:00:00", 15)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="./synthetic")
    ap.add_argument("--seconds", type=int, default=8)
    ap.add_argument("--long-seconds", type=int, default=40)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args()
    make_all(a.out, a.seconds, a.long_seconds, a.ffmpeg)
    print("created in", a.out)
