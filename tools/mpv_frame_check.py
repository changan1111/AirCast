#!/usr/bin/env python3
"""Proves that the frame numbers AirCast would store for an mpv mark are the right frames.  Read-only: files are only ever read.

  python tools/mpv_frame_check.py FILE [FILE ...]                 # your real files (MXF / MP4 ...), N positions each
  python tools/mpv_frame_check.py --synthetic /tmp/chk FILE ...   # also makes a few small test files (MP4 with B-frames, an MP4 with a big start offset)
  options: --samples 12   --mpv mpv   --ffmpeg ffmpeg   --ffprobe ffprobe   --no-picture   --json report.json

What it does, per file and per position N (first frame, GOP edges, middle, the last frames of the file, random ones):
  TRUTH    ffprobe reads every video packet timestamp. Frame N is the N-th frame in presentation order; its time is measured from the first frame.
  SEEK     real mpv (headless: --no-config --vo=null, exact seeking) runs the REAL mpv/aircast.lua in its probe mode: it seeks to frame N and
           reports the time the script would send (seconds from the first video frame of the file).
  STEP     mpv seeks 3 frames BEFORE N and steps forward with frame-step (the "." key); then back-steps from 3 frames AFTER N (the "," key).
  PICTURE  mpv writes the frame it shows to a PNG; it is compared with every frame ffmpeg decodes from the file. The closest one must be frame N.
  Then the SERVER RULE (backend/app/media/mpvtime.py, the very code the server uses) turns mpv's seconds into frame numbers:
     In  = nearest(time of first included frame)          must equal N
     Out = nearest(time of LAST included frame) + 1       must equal N + 1   (exclusive end)
Exit code 0 = every sample exact. 1 = at least one sample wrong: the report names the file type; the server then must refuse pieces for that type
(set AIRCAST_MPV_REFUSE_TYPES, for example "mp4:h264").
"""
import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
from app.media import mpvmarks as MM  # noqa: E402  (the server's own rule: the code that stores the frames)


class M:
    """In and Out exactly as the server converts them (convert_piece), seen from a single time."""
    @staticmethod
    def in_frame(t, fps):
        return MM.convert_piece(t, t, fps, None)[0]

    @staticmethod
    def out_exclusive(t, fps):
        return MM.convert_piece(t, t, fps, None)[1]

SCRIPT = HERE.parent / "mpv" / "aircast.lua"      # the REAL script editors run; its probe mode (aircast-probe=yes) is what is measured


def run(cmd, timeout=120, text=True):
    return subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                          timeout=timeout, universal_newlines=text)


def frac(s):
    try:
        return Fraction(str(s).replace(":", "/"))
    except Exception:
        return Fraction(0)


# ----------------------------------------------------------------------------------------------- truth (ffprobe)
def truth(ffprobe, path):
    """Frame times in presentation order, measured from the first frame, plus the exact frame rate."""
    p = run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate,avg_frame_rate,codec_name",
             "-of", "json", path])
    st = json.loads(p.stdout)["streams"][0]
    fps = frac(st["r_frame_rate"])
    p = run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time", "-of", "csv=p=0", path], 600)
    times = []
    for line in p.stdout.splitlines():
        a = [x for x in line.split(",") if x and x != "N/A"]
        if a:
            times.append(float(a[0]))
    times.sort()
    if not times:
        raise RuntimeError("ffprobe found no video packets in %s" % path)
    rel = [t - times[0] for t in times]
    max_dev = max(abs(rel[i] - float(Fraction(i) / fps)) for i in range(len(rel)))
    return {"fps": fps, "codec": st.get("codec_name"), "rel": rel, "n": len(rel), "first_pts": times[0],
            "cfr": max_dev < 0.25 / float(fps), "max_dev_frames": max_dev * float(fps)}


# ----------------------------------------------------------------------------------------------- mpv
def mpv_time(mpv, script, path, start, steps=0):
    """Runs the real aircast.lua in probe mode: it finds the file's time origin the way it does for an editor, seeks to `start`
    (mpv time), makes `steps` frame-steps (negative = back) and prints the position RELATIVE to the first video frame."""
    cmd = [mpv, "--no-config", "--no-terminal", "--idle=no", "--audio=no", "--hr-seek=yes", "--vo=null", "--pause=yes",
           "--start=%.9f" % start, "--script=%s" % script, "--script-opts=aircast-probe=yes,aircast-probe_steps=%d" % steps, path]
    p = run(cmd, 90)
    for line in p.stdout.splitlines():
        if line.startswith("PROBE "):
            j = json.loads(line[6:])
            j["time_pos_rel"] = j["t_rel"]
            return j
    return {"error": (p.stderr or p.stdout or "no output from mpv")[-300:].strip(), "t_rel": None}


def mpv_picture(mpv, ffmpeg, path, start, outdir, size=(320, 180)):
    for f in Path(outdir).glob("*.png"):
        f.unlink()
    cmd = [mpv, "--no-config", "--no-terminal", "--idle=no", "--audio=no", "--hr-seek=yes", "--vo=image", "--vo-image-format=png",
           "--vf=format=fmt=gray", "--vo-image-outdir=%s" % outdir, "--frames=1", "--start=%.9f" % start, path]
    run(cmd, 90)
    pngs = sorted(Path(outdir).glob("*.png"))
    if not pngs:
        return None
    return gray(ffmpeg, str(pngs[0]), size)


def gray(ffmpeg, path, size):
    import numpy as np
    p = run([ffmpeg, "-v", "error", "-i", path, "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=%d:%d:flags=area,format=gray" % size,
             "-f", "rawvideo", "-"], 120, text=False)
    return np.frombuffer(p.stdout, dtype="uint8").astype("float32")


def norm(a):
    """Remove brightness/contrast differences (mpv's PNG is full-range RGB, ffmpeg's grey frames are limited-range YUV)."""
    a = a - a.mean(axis=-1, keepdims=True)
    return a / (a.std(axis=-1, keepdims=True) + 1e-6)


def decode_all(ffmpeg, path, size=(320, 180)):
    """Every frame ffmpeg decodes, in order, small and grey. Frames are passed through untouched (no duplicated or dropped frames)."""
    import numpy as np
    base = [ffmpeg, "-v", "error", "-i", path, "-map", "0:v:0", "-vf", "scale=%d:%d:flags=area,format=gray" % size]
    p = run(base + ["-fps_mode", "passthrough", "-f", "rawvideo", "-"], 900, text=False)
    if p.returncode != 0:                                  # older ffmpeg: the same thing under its old name
        p = run(base + ["-vsync", "0", "-f", "rawvideo", "-"], 900, text=False)
    a = np.frombuffer(p.stdout, dtype="uint8").astype("float32")
    n = a.size // (size[0] * size[1])
    return norm(a[: n * size[0] * size[1]].reshape(n, size[0] * size[1]))


def motion_mask(pics):
    """Pixels that change over the file. Comparing only these separates frames sharply: the static parts of a picture are the same in
    every frame, so they only add the constant difference between mpv's PNG and ffmpeg's decode."""
    import numpy as np
    sd = pics.std(axis=0)
    m = sd >= np.percentile(sd, 80)
    return m if m.sum() >= 200 else np.ones_like(m)


# ----------------------------------------------------------------------------------------------- one file
def positions(n, samples, seed):
    base = [0, 1, 2, 11, 12, 13, n // 2, n - 3, n - 2, n - 1]
    rng = random.Random(seed)
    base += [rng.randrange(0, n) for _ in range(max(0, samples - len(base)))]
    return sorted({p for p in base if 0 <= p < n})


def check_file(path, a, script, tmp):
    T = truth(a.ffprobe, path)
    fps, rel, n = T["fps"], T["rel"], T["n"]
    res = {"file": path, "ext": os.path.splitext(path)[1].lower(), "type": "%s:%s" % (os.path.splitext(path)[1].lower().lstrip("."), (T["codec"] or "").lower()), "codec": T["codec"], "fps": str(fps), "frames": n,
           "first_pts_s": round(T["first_pts"], 6), "cfr": T["cfr"], "rows": [], "problems": [], "notes": []}
    if not T["cfr"]:
        res["problems"].append("the frame times are not constant (max deviation %.2f frames): AirCast counts frames at a fixed rate, so "
                               "pieces for this file must be refused" % T["max_dev_frames"])
    pics = None
    if not a.no_picture:
        try:
            pics = decode_all(a.ffmpeg, path)
            if pics.shape[0] != n:
                res["notes"].append("ffmpeg decodes %d frames but ffprobe lists %d packets: picture check skipped for this file" % (pics.shape[0], n))
                pics = None
        except ImportError:
            res["notes"].append("numpy is missing: picture check skipped (pip install numpy)")
    mask = motion_mask(pics) if pics is not None else None
    origin = (mpv_time(a.mpv, script, path, 0) or {}).get("origin") or 0.0     # where mpv puts the first video frame (0 for normal files)
    res["mpv_origin_s"] = origin
    pic_dir = os.path.join(tmp, "png")
    os.makedirs(pic_dir, exist_ok=True)
    for N in positions(n, a.samples, a.seed):
        row = {"frame": N, "time_s": rel[N]}
        r = mpv_time(a.mpv, script, path, origin + rel[N])
        row["mpv_time"] = r.get("t_rel")
        row["mpv_est_frame"] = r.get("est_frame")
        row["mpv_fps"] = r.get("fps")
        if r.get("t_rel") is None:
            row["seek_ok"] = False
            row["note"] = r.get("error")
        else:
            row["in"], row["out_excl"] = M.in_frame(r["t_rel"], fps), M.out_exclusive(r["t_rel"], fps)
            row["seek_ok"] = (row["in"] == N and row["out_excl"] == N + 1)
        k = min(3, N)                                   # forward steps ("." key)
        r = mpv_time(a.mpv, script, path, origin + rel[N - k], k)
        row["step_in"] = M.in_frame(r["t_rel"], fps) if r.get("t_rel") is not None else None
        row["step_ok"] = row["step_in"] == N
        k = min(3, n - 1 - N)                           # back-steps (the "," key)
        r = mpv_time(a.mpv, script, path, origin + rel[N + k], -k)
        row["back_in"] = M.in_frame(r["t_rel"], fps) if r.get("t_rel") is not None else None
        row["back_ok"] = row["back_in"] == N
        if pics is not None:
            v = mpv_picture(a.mpv, a.ffmpeg, path, origin + rel[N], pic_dir)
            if v is None or v.size != pics.shape[1]:
                row["pic_ok"], row["pic_frame"] = False, None
            else:
                import numpy as np
                d = np.abs(pics[:, mask] - norm(v)[None, mask]).mean(axis=1)
                order = np.argsort(d)
                row["pic_frame"] = int(order[0])
                row["pic_err"], row["pic_next_err"] = round(float(d[order[0]]), 5), round(float(d[order[1]]), 5)
                # luma-only picture: the right frame is normally several times closer than any other frame (at least 1.25 times closer is required).
                # If the best two are almost equal the picture is static there: inconclusive (n/a), never a pass or a failure.
                conclusive = d[order[1]] >= d[order[0]] * 1.25
                row["pic_ok"] = (row["pic_frame"] == N) if conclusive else None
        else:
            row["pic_ok"] = None
        res["rows"].append(row)
    for row in res["rows"]:
        bad = [k for k in ("seek_ok", "step_ok", "back_ok", "pic_ok") if row.get(k) is False]
        if bad:
            res["problems"].append("frame %d: %s" % (row["frame"], ", ".join(bad)))
    res["exact"] = not res["problems"]
    return res


def make_synthetic(out, ffmpeg):
    os.makedirs(out, exist_ok=True)
    src = ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "6",
           "-c:v", "libx264", "-preset", "ultrafast", "-bf", "2", "-g", "12", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    f1, f2, f3 = (os.path.join(out, x) for x in ("mp4_bframes_25.mp4", "mp4_start_offset_25.mp4", "mp4_2997.mp4"))
    run([ffmpeg, "-v", "error", "-y"] + src + [f1])
    run([ffmpeg, "-v", "error", "-y"] + src + ["-output_ts_offset", "3600", f2])
    run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30000/1001", "-t", "6", "-c:v", "libx264",
         "-preset", "ultrafast", "-bf", "2", "-pix_fmt", "yuv420p", f3])
    return [f for f in (f1, f2, f3) if os.path.exists(f)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--samples", type=int, default=12)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--mpv", default="mpv")
    ap.add_argument("--script", default=str(SCRIPT), help="the aircast.lua to test (default: mpv/aircast.lua of this project)")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--ffprobe", default="ffprobe")
    ap.add_argument("--no-picture", action="store_true", help="skip the picture comparison (needs numpy)")
    ap.add_argument("--synthetic", metavar="DIR", help="also create small MP4 test files in DIR and check them")
    ap.add_argument("--json", metavar="FILE", help="write the full report as JSON")
    a = ap.parse_args()
    files = list(a.files)
    if a.synthetic:
        files += make_synthetic(a.synthetic, a.ffmpeg)
    if not files:
        ap.error("give at least one file (or --synthetic DIR)")
    try:
        v = run([a.mpv, "--version"]).stdout.splitlines()[0]
    except Exception:
        sys.exit("mpv was not found (%s). Install mpv or pass --mpv /path/to/mpv" % a.mpv)
    print("mpv:", v)
    tmp = tempfile.mkdtemp(prefix="mpvchk_")
    script = str(a.script)
    if not os.path.isfile(script):
        sys.exit("aircast.lua not found at %s (use --script)" % script)
    report, bad_exts = [], set()
    for f in files:
        print("\n== %s" % f)
        r = check_file(f, a, script, tmp)
        report.append(r)
        print("   %s, %s fps, %d frames, first timestamp %.3f s, constant rate: %s, mpv time of first picture: %.3f s" % (
            r["codec"], r["fps"], r["frames"], r["first_pts_s"], r["cfr"], r["mpv_origin_s"]))
        print("   %-7s %-9s %-9s %-7s %-7s %-8s %-8s %s" % ("frame", "mpv time", "server In", "Out+", "step", "backstep", "picture", ""))
        for x in r["rows"]:
            print("   %-7d %-9s %-9s %-7s %-7s %-8s %-8s %s" % (
                x["frame"], ("%.4f" % x["mpv_time"]) if x.get("mpv_time") is not None else "-", x.get("in", "-"), x.get("out_excl", "-"),
                "ok" if x.get("step_ok") else "WRONG", "ok" if x.get("back_ok") else "WRONG",
                {True: "ok", False: "WRONG", None: "n/a"}[x.get("pic_ok")], x.get("note", "") or ""))
        for p in r["notes"]:
            print("   note:", p)
        for p in r["problems"]:
            print("   PROBLEM:", p)
        print("   RESULT:", "EXACT on every sample" if r["exact"] else "NOT EXACT")
        if not r["exact"]:
            bad_exts.add(r["type"])
    if a.json:
        json.dump(report, open(a.json, "w"), indent=1, default=str)
    print("\n" + "=" * 70)
    if bad_exts:
        print("NOT EXACT for: %s\nRefuse pieces for these types until fixed: AIRCAST_MPV_REFUSE_TYPES=%s" % (
            ", ".join(sorted(bad_exts)), ",".join(sorted(bad_exts))))
        sys.exit(1)
    print("All %d file(s) exact: the server stores the same frame mpv shows." % len(report))


if __name__ == "__main__":
    main()
