"""Live capture of a recording that is still being written. Pure helpers plus small ffprobe/ffmpeg wrappers (no database).

FFmpeg follows the growing file SEQUENTIALLY from its first byte (`-follow 1`, no seeking) and writes finished MP4 segments. Every
decoded frame is written exactly once (passthrough, no duplicate or dropped frames), so a frame's position in the capture is its
position in the original file. The segments serve two purposes:
  * a view-only live preview;
  * the source of INSTANT (provisional) clips. The original file itself is never cut while it grows (cuts from it land on wrong
    frames, see docs/GROWING_FILES.md). When the recording is finished the same frames are re-cut from the original at full quality."""
import json
import os
import re
import subprocess
from fractions import Fraction

from . import timecode as T

SEG_NAME = re.compile(r"^seg_\d{5}\.mp4$")
CAP_NAME = re.compile(r"^cap_\d{5}\.mkv$")


class NotCaptured(Exception):
    """The requested frames have not been captured yet."""


def passthrough_args(ffver):
    return ["-fps_mode", "passthrough"] if tuple(ffver) >= (5, 1) else ["-vsync", "passthrough"]


def _transcode_out(outdir, seg_s, height, audio, ffver, crf):
    out = ["-map", "0:v:0"]
    out += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "160k" if height > 400 else "64k", "-ac", "2", "-ar", "48000"] if audio else ["-an"]
    vf = "yadif=0:-1:1,scale=w='trunc(iw*sar/2)*2':h=ih,scale=-2:'min(ih,%d)',setsar=1" % int(height)
    return out + ["-vf", vf] + passthrough_args(ffver) + [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(int(crf)), "-pix_fmt", "yuv420p",
        "-g", "25", "-sc_threshold", "0", "-force_key_frames", "expr:gte(t,n_forced*%d)" % int(seg_s),
        "-f", "segment", "-segment_time", str(int(seg_s)), "-reset_timestamps", "1", "-segment_format", "mp4",
        "-segment_format_options", "movflags=+faststart", "-segment_list", os.path.join(str(outdir), "segments.csv"),
        "-segment_list_type", "csv", "-segment_list_flags", "+live", os.path.join(str(outdir), "seg_%05d.mp4")]


def build_cmd(ffmpeg, src, outdir, seg_s=4, idle_s=60, height=720, audio=True, ffver=(6, 0), crf=20, mode="transcode", preview_height=360):
    """mode='transcode': one output, the re-encoded capture (also the preview).
    mode='copy': TWO outputs from one read of the file: (1) the ORIGINAL picture and sound copied unchanged into Matroska parts under
    <outdir>/cap/ (what instant clips are cut from), (2) a small 360p H.264 preview. Copy parts start at a key frame, so they only
    work when the stream's GOPs are closed or intra-only: the worker checks that and falls back to 'transcode' (see verify_copy)."""
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error"]
    if mode == "copy":
        cmd += ["-fflags", "+genpts"]          # a growing MXF has no index yet, so copied packets arrive without timestamps: generate them
    cmd += ["-follow", "1", "-rw_timeout", str(int(idle_s * 1_000_000)), "-i", "file:" + str(src)]
    if mode == "copy":
        cap = os.path.join(str(outdir), "cap")
        cmd += ["-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-f", "segment", "-segment_time", str(int(seg_s)), "-reset_timestamps", "1",
                "-segment_format", "matroska", "-segment_list", os.path.join(cap, "cap.csv"), "-segment_list_type", "csv", "-segment_list_flags", "+live",
                os.path.join(cap, "cap_%05d.mkv")]
        return cmd + _transcode_out(outdir, seg_s, preview_height, audio, ffver, 28)
    return cmd + _transcode_out(outdir, seg_s, height, audio, ffver, crf)


def parse_list(text, pattern=SEG_NAME):
    """segments.csv lines are 'name,start,end' and are written only when a segment is FINISHED."""
    out = []
    for line in (text or "").splitlines():
        p = line.strip().split(",")
        if len(p) >= 3 and pattern.match(p[0]):
            try:
                out.append({"name": p[0], "start": float(p[1]), "end": float(p[2])})
            except ValueError:
                pass
    return out


def viewable_until(segs):
    return max((s["end"] for s in segs), default=0.0)


def tc_at(start_tc, fps, seconds):
    """Timecode `seconds` after the file start. None when the start timecode is unknown."""
    if not start_tc:
        return None
    try:
        fps = Fraction(fps)
        drop = ";" in start_tc
        n = T.tc_to_frames(start_tc, fps, drop) + int(round(seconds * float(fps)))
        return T.frames_to_tc(n % T.frames_per_day(fps, drop), fps, drop)
    except (ValueError, TypeError, ZeroDivisionError):
        return None


# ------------------------------------------------------------------ frame table: exact frame position of every segment
def count_frames(ffprobe, path):
    """Number of video packets (= frames) in one capture segment. JSON output, first stream only: with the plain csv output some containers and
    ffprobe versions list the same stream twice ('100\\n\\n100'), which crashed the live preview job with 'invalid literal for int()'."""
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=120)
    try:
        sts = json.loads(r.stdout or "{}").get("streams") or []
        return int(sts[0]["nb_read_packets"])
    except (ValueError, IndexError, KeyError, TypeError):
        raise RuntimeError("cannot count the frames of %s (ffprobe said: %s)" % (path, (r.stdout or r.stderr or "nothing").strip()[:200]))


def read_frames(outdir):
    try:
        return json.loads(open(os.path.join(str(outdir), "frames.json")).read())
    except (OSError, ValueError):
        return {"segments": []}


def update_frames(outdir, ffprobe, mode="transcode"):
    """Add every newly FINISHED capture segment to frames.json with its exact frame count and first frame index. Returns the table.
    Names are relative to outdir ('cap/cap_00000.mkv' in copy mode)."""
    table = read_frames(outdir)
    table["mode"] = mode
    have = {x["name"] for x in table["segments"]}
    sub, pat, lst = ("cap/", CAP_NAME, os.path.join(str(outdir), "cap", "cap.csv")) if mode == "copy" else ("", SEG_NAME, os.path.join(str(outdir), "segments.csv"))
    try:
        finished = parse_list(open(lst).read(), pat)
    except OSError:
        return table
    changed = False
    for sg in finished:
        name = sub + sg["name"]
        if name in have:
            continue
        n = count_frames(ffprobe, os.path.join(str(outdir), name))
        table["segments"].append({"name": name, "start_frame": sum(x["n_frames"] for x in table["segments"]), "n_frames": n})
        changed = True
    if changed:
        tmp = os.path.join(str(outdir), "frames.json.tmp")
        open(tmp, "w").write(json.dumps(table))
        os.replace(tmp, os.path.join(str(outdir), "frames.json"))
    return table


def verify_copy(ffprobe, path):
    """(packets, decodable frames) of one copied part. They differ when the part starts with frames that need the previous part (open GOP):
    FFmpeg then silently drops those frames, which would make frame positions wrong. Copy mode is only used when they are equal."""
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets", "-count_frames", "-show_entries", "stream=nb_read_packets,nb_read_frames", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=300)
    try:
        st = json.loads(r.stdout or "{}").get("streams", [{}])[0]
        return int(st.get("nb_read_packets") or 0), int(st.get("nb_read_frames") or 0)
    except (ValueError, IndexError):
        return 0, -1


def probe_header(ffprobe, src):
    """Start timecode, frame rate and the same kind of description the indexer keeps (size, pixel shape, interlace, audio channels)."""
    r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                        "format_tags=timecode:stream_tags=timecode:stream=codec_type,width,height,sample_aspect_ratio,field_order,channels,r_frame_rate",
                        "-of", "json", "file:" + str(src)], capture_output=True, text=True, timeout=60)
    try:
        j = json.loads(r.stdout or "{}")
    except ValueError:
        return None
    sts = j.get("streams", [])
    v = next((x for x in sts if x.get("codec_type") == "video"), None)
    if not v or not v.get("r_frame_rate"):
        return None
    tcs = [(j.get("format") or {}).get("tags", {}).get("timecode")] + [(x.get("tags") or {}).get("timecode") for x in sts]
    sar = (v.get("sample_aspect_ratio") or "1").replace(":", "/")
    if sar in ("N/A", "0/1", "0/0"):
        sar = "1"
    return {"tc": next((t for t in tcs if t), None), "fps": v["r_frame_rate"],
            "info": {"video": {"fps": v["r_frame_rate"], "width": v.get("width"), "height": v.get("height"), "sar": sar},
                     "audio": [{"channels": x.get("channels") or 2} for x in sts if x.get("codec_type") == "audio"],
                     "interlaced": v.get("field_order") in ("tt", "bb", "tb", "bt")}}


def captured_frames(table):
    return sum(s["n_frames"] for s in table["segments"])


def plan_clip(table, i0, i1):
    """Which segments cover file frames [i0, i1) and where the clip starts inside their concatenation."""
    segs = table["segments"]
    if i0 < 0 or i1 <= i0:
        raise ValueError("invalid range")
    if i1 > captured_frames(table):
        raise NotCaptured("frames up to %d are captured, %d was asked" % (captured_frames(table), i1))
    cover = [s for s in segs if s["start_frame"] + s["n_frames"] > i0 and s["start_frame"] < i1]
    return {"names": [s["name"] for s in cover], "in_local": i0 - cover[0]["start_frame"], "n": i1 - i0}


def concat_list(paths):
    return "".join("file '%s'\n" % str(p).replace("'", "'\\''") for p in paths)


def mezz_info(meta):
    """Description of the capture files for the export command. Copy mode: the ORIGINAL's description (same picture, same interlace, same audio).
    Transcode mode: progressive, square pixels, stereo."""
    if meta.get("mode") == "copy" and meta.get("info"):
        return meta["info"]
    m = meta.get("mezz") or {}
    return {"video": {"fps": meta.get("fps") or "25/1", "width": m.get("width", 1280), "height": m.get("height", 720), "sar": "1"},
            "audio": [{"channels": 2}] if m.get("audio") else [], "interlaced": False}


def probe_mezz(ffprobe, path):
    r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=60)
    try:
        st = json.loads(r.stdout or "{}").get("streams", [])
    except ValueError:
        return {}
    v = next((x for x in st if x.get("codec_type") == "video"), {})
    return {"width": v.get("width"), "height": v.get("height"), "audio": any(x.get("codec_type") == "audio" for x in st)}
