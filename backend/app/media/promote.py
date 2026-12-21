"""Turn a FINISHED live capture into the recording's preview (proxy), so a recording that was captured while it was written opens with no wait.

The capture already holds every frame exactly once (see livepreview.py), so this is only a join of its small preview parts. It is used ONLY when
all of this holds, otherwise the preview is built from the original the normal way (nothing is lost, it is just slower):
  * the capture ended cleanly and the file did not change afterwards (its size now equals the size the capture ended with);
  * the preview parts are numbered without a gap, and their frames add up to exactly the recording's frame count;
  * the capture's own frame table (exact per-part counts) says the same;
  * after joining, the file has exactly that many frames and frame k sits at k/fps (checked on the result, not assumed).
Frame times are made exact by telling the joiner the true length of each part (frames / fps) instead of trusting stream lengths."""
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from . import livepreview as LP

MAX_TIME_ERROR_S = 0.002      # frame k must sit within 2 ms of k/fps


class Skip(Exception):
    """The capture cannot be used as the preview (the message says why). Not an error."""


def _meta(d):
    try:
        return json.loads((Path(d) / "meta.json").read_text())
    except (OSError, ValueError):
        raise Skip("there is no capture for this recording")


def plan(d, ffprobe, rec):
    """[(path, n_frames)] in order, or raises Skip. rec needs size_bytes and n_frames (the container's count)."""
    d = Path(d)
    meta = _meta(d)
    if not meta.get("ended_at"):
        raise Skip("the capture did not finish (the worker stopped or restarted while it ran)")
    if meta.get("src_size") != rec["size_bytes"]:
        raise Skip("the file changed after the capture ended")
    try:
        segs = LP.parse_list((d / "segments.csv").read_text())
    except OSError:
        raise Skip("the capture has no parts")
    if not segs:
        raise Skip("the capture has no parts")
    segs.sort(key=lambda x: x["name"])
    if [int(x["name"][4:9]) for x in segs] != list(range(len(segs))):
        raise Skip("a part of the capture is missing")
    table = LP.read_frames(d)
    n = int(rec["n_frames"] or 0)
    if not n or LP.captured_frames(table) != n:
        raise Skip("the capture holds %d frames but the recording has %s" % (LP.captured_frames(table), n or "an unknown number"))
    paths = [d / x["name"] for x in segs]
    if not all(p.is_file() for p in paths):
        raise Skip("a part of the capture is missing")
    known = {x["name"]: x["n_frames"] for x in table["segments"]}                   # transcode mode: the table lists these very parts
    if all(x["name"] in known for x in segs):
        counts = [known[x["name"]] for x in segs]
    else:                                                                           # copy mode: the table lists the copied originals; count the preview parts
        with ThreadPoolExecutor(4) as ex:
            counts = list(ex.map(lambda p: LP.count_frames(ffprobe, p), paths))
    if sum(counts) != n:
        raise Skip("the preview parts hold %d frames but the recording has %d" % (sum(counts), n))
    return list(zip(paths, counts))


def has_audio(ffprobe, path):
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, timeout=60)
    return bool(r.stdout.strip())


def lead_in(ffprobe, path):
    """Seconds before the first frame of a part (the picture delay H.264 with B-frames has; 0.08 s for 2 frames at 25 fps)."""
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=start_time", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, timeout=60)
    try:
        return max(0.0, float(r.stdout.split()[0].split(",")[0]))
    except (ValueError, IndexError):
        return 0.0


def concat_text(parts, fps, lead=0.0):
    """Concat list in which every part has its TRUE length (frames / fps). Joined, frame k then sits at exactly k/fps (+ `lead` for all).
    The joiner keeps the first part's lead-in but removes it from the later ones, so the first part is declared `lead` longer."""
    fps = Fraction(fps)
    return "".join("file '%s'\nduration %.9f\n" % (str(p).replace("'", "'\\''"), float(Fraction(n) / fps) + (lead if i == 0 else 0.0))
                   for i, (p, n) in enumerate(parts))


def join_cmd(ffmpeg, lst, out, audio, audio_kbps=128, lead=0.0):
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-map", "0:v:0", "-c:v", "copy"]
    if audio:       # parts are separate AAC streams: encode once so there are no gaps or overlaps at the joins
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "%dk" % max(24, min(int(audio_kbps), 192)), "-af", "aresample=async=1"]
    if lead:        # first picture at time 0 (the lead-in becomes an edit list, as in every proxy FFmpeg makes)
        cmd += ["-output_ts_offset", "%.6f" % -lead]
    return cmd + ["-movflags", "+faststart", "-write_tmcd", "0", "-f", "mp4", str(out)]


def time_error(ffprobe, path, fps):
    """(first frame time, largest |time - k/fps| over all frames, frame count) from the file's own timestamps."""
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, timeout=600)
    ts = sorted(float(x.split(",")[0]) for x in r.stdout.split() if x.split(",")[0] not in ("", "N/A"))
    if not ts:
        return 0.0, 1e9, 0
    f = float(Fraction(fps))
    off = ts[0]
    return off, max(abs(t - off - k / f) for k, t in enumerate(ts)), len(ts)


def promote(ffmpeg, ffprobe, d, rec, fps, out, tmp_dir, tag, audio_kbps=128):
    """Join the capture into `out`. Returns the frame count. Raises Skip when it cannot be done exactly (nothing is left behind)."""
    parts = plan(d, ffprobe, rec)
    work = Path(tmp_dir) / ("promote_%s" % tag)
    shutil.rmtree(str(work), ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    try:
        lst, tmp = work / "parts.txt", work / "joined.mp4"
        lead = lead_in(ffprobe, parts[0][0])
        lst.write_text(concat_text(parts, fps, lead))
        r = subprocess.run([str(c) for c in join_cmd(ffmpeg, lst, tmp, has_audio(ffprobe, parts[0][0]), audio_kbps, lead)], capture_output=True, stdin=subprocess.DEVNULL, timeout=3600)
        if r.returncode != 0 or not tmp.exists():
            raise Skip("joining failed: %s" % (r.stderr.decode("utf-8", "replace").strip().splitlines() or ["?"])[-1][:200])
        total = sum(n for _, n in parts)
        off, err, n = time_error(ffprobe, tmp, fps)
        if n != total:
            raise Skip("the joined file has %d frames, expected %d" % (n, total))
        if abs(off) > MAX_TIME_ERROR_S or err > MAX_TIME_ERROR_S:
            raise Skip("frame times in the joined file are off by up to %.0f ms (first frame at %.3f s)" % (max(err, abs(off)) * 1000, off))
        os.replace(str(tmp), str(out))
        return total
    finally:
        shutil.rmtree(str(work), ignore_errors=True)
