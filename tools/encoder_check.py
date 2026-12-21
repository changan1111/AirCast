#!/usr/bin/env python3
"""Which H.264 encoders work on this machine, and how fast (preview-size picture)?

    python tools/encoder_check.py [--file "Z:\\path\\recording.mxf"] [--ffmpeg ffmpeg] [--seconds 20]

Tries software x264 and the hardware encoders (NVIDIA NVENC, Intel QuickSync, AMD AMF, Apple VideoToolbox). With --file it uses a real
recording, so the number includes decoding the original (usually the slow part for XDCAM/MPEG-2, which no GPU encoder speeds up).
Without it, a synthetic 1080p picture is used and the number is the encoder alone.
A working hardware encoder is only worth using for previews if its 'x real time' is clearly higher than x264 in the --file test.
"""
import argparse
import subprocess
import time

ENC = [("libx264", ["-preset", "veryfast", "-crf", "26"]),
       ("h264_nvenc", ["-preset", "p1", "-cq", "30", "-b:v", "0"]),
       ("h264_qsv", ["-preset", "veryfast", "-global_quality", "30"]),
       ("h264_amf", ["-quality", "speed", "-rc", "cqp", "-qp_i", "30", "-qp_p", "30"]),
       ("h264_videotoolbox", ["-q:v", "60"])]


def run(cmd):
    t = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True)
    return time.time() - t, p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--seconds", type=int, default=20)
    a = ap.parse_args()
    listed = run([a.ffmpeg, "-hide_banner", "-encoders"])[1].stdout
    src = ["-ss", "60", "-t", str(a.seconds), "-i", a.file] if a.file else ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=25", "-t", str(a.seconds)]
    print("input: %s, %d s\n" % (a.file or "synthetic 1080p25", a.seconds))
    for name, opts in ENC:
        if name not in listed:
            print("%-18s not in this FFmpeg build" % name)
            continue
        t, p = run([a.ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error"] + src + ["-an", "-vf", "scale=-2:540,format=yuv420p", "-c:v", name] + opts + ["-f", "null", "-"])
        if p.returncode != 0:
            why = (p.stderr.strip().splitlines() or ["failed"])[-1][:90]
            print("%-18s listed but does NOT work here (%s)" % (name, why))
        else:
            print("%-18s works: %.1fx real time" % (name, a.seconds / t))
    print("\nThe preview builder uses libx264. Tell me which hardware encoder works and I will add it as an option.")


if __name__ == "__main__":
    main()
