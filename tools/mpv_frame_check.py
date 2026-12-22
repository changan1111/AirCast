#!/usr/bin/env python3
"""Frame-accuracy proof for In/Out marks set in mpv.

For each file it picks positions (first frame, last frame, near the end, random ones), asks ffprobe for the exact frame at each
(by presentation time), asks mpv what time it reports when it shows that same frame, turns that time into a frame number with the
SAME rule the AirCast server uses (backend/app/media/mpvmarks.py), and compares with the true frame number.
Both ends of a piece are checked: the first included frame (in) and the last included frame, whose exclusive end is last + 1.

  python tools/mpv_frame_check.py FILE [FILE ...] [--n 8] [--mpv mpv] [--seed 1]
  python tools/mpv_frame_check.py FILE --no-mpv      # arithmetic only (ffprobe times through the server rule). Does NOT prove mpv.

Exit code 0 = every sample exact. Otherwise it prints the AIRCAST_MPV_REFUSE_TYPES value that makes the server refuse marks from mpv
for the file types that failed, instead of saving a wrong frame.
It also compares the picture mpv shows with that frame and its neighbours.
Needs ffprobe and ffmpeg on the PATH, and mpv for the real proof (run it on an editor PC, with files from the NAS).
"""
import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from app.media import mpvmarks as MM      # the one rule that turns time into a frame number

HELPER = r'''
local out = mp.get_opt("aircast_check-out")
mp.register_event("playback-restart", function()
    local t = mp.get_property_number("time-pos")
    local f = io.open(out, "w")
    f:write(string.format("%.9f", t or -1))
    f:close()
    mp.commandv("screenshot-to-file", mp.get_opt("aircast_check-shot"), "video")
    mp.command("quit")
end)
'''


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def probe_stream(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,r_frame_rate,field_order",
             "-of", "json", path])
    s = json.loads(r.stdout)["streams"][0]
    n, d = s["r_frame_rate"].split("/")
    return s["codec_name"], Fraction(int(n), int(d)), s.get("field_order", "")


def frame_times(path):
    """Presentation time of every frame, in display order (index = frame number counted from the first frame of the file)."""
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", path])
    ts = [float(x) for x in r.stdout.split() if x not in ("N/A", "")]
    if not ts:     # some files give no packet times: decode and use the frame times
        r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=best_effort_timestamp_time", "-of", "csv=p=0", path])
        ts = [float(x) for x in r.stdout.split() if x not in ("N/A", "")]
    return sorted(ts)


def gray(path, frame=None):
    """One small grey picture: of an image file, or of frame number `frame` of a video."""
    vf = ("select=eq(n\\,%d)," % frame if frame is not None else "") + "scale=160:90"
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-vf", vf, "-frames:v", "1",
                        "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True)
    return r.stdout


def picture_check(path, shot, k, n_frames):
    """Is the picture mpv showed really frame k? 'ok', 'WRONG', or 'unsure' when a neighbour looks the same."""
    seen = gray(shot) if os.path.exists(shot) else b""
    diff = {}
    for j in (k - 1, k, k + 1):
        if 0 <= j < n_frames:
            ref = gray(path, j)
            if seen and len(ref) == len(seen):
                diff[j] = sum(abs(a - b) for a, b in zip(seen, ref))
    if k not in diff or diff[k] > min(diff.values()):
        return "WRONG"
    return "unsure" if list(diff.values()).count(diff[k]) > 1 else "ok"


def mpv_time(mpv, path, t, helper, out, shot):
    """What mpv reports as time-pos after it shows the frame at file time t (paused, precise seek)."""
    for old in (out, shot):
        if os.path.exists(old):
            os.remove(old)
    run([mpv, "--no-config", "--vo=null", "--ao=null", "--pause", "--hr-seek=yes", "--start=%.9f" % t, "--really-quiet",
         "--script=" + helper, "--script-opts=aircast_check-out=%s,aircast_check-shot=%s" % (out, shot), path], timeout=60)
    if not os.path.exists(out):
        raise RuntimeError("mpv gave no time (is mpv installed, and does it run scripts?)")
    return float(open(out).read())


def positions(n_frames, n, rng):
    fixed = [0, 1, n_frames - 1, n_frames - 2, max(0, n_frames - 26)]
    pos = [p for p in fixed if 0 <= p < n_frames]
    while len(pos) < n + len(fixed) and n_frames > 6:
        pos.append(rng.randrange(0, n_frames))
    return sorted(set(pos))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--n", type=int, default=8, help="random positions per file (plus first, last and near-the-end ones)")
    ap.add_argument("--mpv", default="mpv")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--no-mpv", action="store_true", help="skip mpv: only checks the arithmetic")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    tmp = tempfile.mkdtemp(prefix="aircast_check_")
    helper, out = os.path.join(tmp, "helper.lua"), os.path.join(tmp, "t.txt")
    open(helper, "w").write(HELPER)
    shot = os.path.join(tmp, "shot.png")
    bad_types, total_bad, unsure = set(), 0, 0
    for path in a.files:
        codec, fps, field = probe_stream(path)
        times = frame_times(path)
        n_frames, first = len(times), times[0]
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        print("\n%s\n  %s/%s  %s fps %s %s  frames %d  first pts %.6f s" % (path, ext, codec, fps, "(%s)" % field if field else "", "", n_frames, first))
        file_bad = 0
        for k in positions(n_frames, a.n, rng):
            t_true = times[k] - first                         # what mpv shows as time-pos when it starts at 0 (rebase-start-time=yes)
            if a.no_mpv:
                t_seen = t_true
            else:
                try:
                    t_seen = mpv_time(a.mpv, path, t_true, helper, out, shot)
                except Exception as e:
                    print("  frame %6d: ERROR %s" % (k, e))
                    file_bad += 1
                    continue
            try:
                got_in, got_out = MM.convert_piece(t_seen, t_seen, fps, n_frames)       # a one-frame piece: In = Out = this frame
            except MM.MarkError as e:
                got_in, got_out = None, None
                print("  frame %6d: server refused: %s" % (k, e))
            ok = (got_in, got_out) == (k, k + 1)
            picture = "not checked" if a.no_mpv else picture_check(path, shot, k, n_frames)
            unsure += picture == "unsure"
            ok = ok and picture != "WRONG"
            file_bad += 0 if ok else 1
            print("  frame %6d  mpv %.6f s  -> in %s, out(exclusive) %s   expected %d, %d   picture %s   %s" % (k, t_seen, got_in, got_out, k, k + 1, picture, "ok" if ok else "MISMATCH"))
        if file_bad:
            bad_types.add("%s:%s" % (ext, codec))
            total_bad += file_bad
    print("\n" + ("ALL EXACT" if not total_bad else "%d MISMATCHES" % total_bad) + ("  (arithmetic only: mpv was NOT run)" if a.no_mpv else ""))
    if unsure:
        print("%d positions looked the same as a neighbouring frame, so the picture could not prove them. Test with moving video." % unsure)
    if bad_types:
        print("Not proven exact for: %s\nSet on the server:  AIRCAST_MPV_REFUSE_TYPES=%s   (marks for these types are then refused, never saved wrong)"
              % (", ".join(sorted(bad_types)), ",".join(sorted(bad_types))))
    return 1 if total_bad else 0


if __name__ == "__main__":
    sys.exit(main())
