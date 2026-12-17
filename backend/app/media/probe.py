"""ffprobe / idet / tail-decode helpers (read-only on the NAS)."""
import json
import re
import subprocess
from fractions import Fraction

from ..config import get_settings


class ProbeError(Exception):
    pass


def _run(cmd, timeout=120):
    try:
        p = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except FileNotFoundError:
        raise ProbeError("executable not found: %s" % cmd[0])
    except subprocess.TimeoutExpired:
        raise ProbeError("timeout running %s" % cmd[0])


def _frac(s):
    try:
        return Fraction(str(s).replace(":", "/"))
    except Exception:
        return Fraction(0)


def probe(path):
    s = get_settings()
    rc, out, err = _run([s.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], 120)
    if rc != 0:
        raise ProbeError((err.strip().splitlines() or ["ffprobe failed"])[-1][:300])
    try:
        j = json.loads(out)
    except Exception:
        raise ProbeError("ffprobe returned invalid JSON")
    fmt, streams = j.get("format", {}), j.get("streams", [])
    v = next((x for x in streams if x.get("codec_type") == "video"), None)
    auds = [x for x in streams if x.get("codec_type") == "audio"]
    info = {"format_name": fmt.get("format_name"),
            "duration": float(fmt["duration"]) if fmt.get("duration") not in (None, "N/A") else None,
            "bit_rate": int(fmt["bit_rate"]) if str(fmt.get("bit_rate", "")).isdigit() else None,
            "video": None, "audio": [], "start_tc": None, "tc_drop": False}
    if v:
        rf, af = _frac(v.get("r_frame_rate", "0/1")), _frac(v.get("avg_frame_rate", "0/1"))
        sar = v.get("sample_aspect_ratio")
        sar_f = _frac(sar) if sar and sar not in ("N/A", "0:1") else Fraction(1)
        info["video"] = {"codec": v.get("codec_name"), "profile": v.get("profile"),
                         "width": v.get("width"), "height": v.get("height"), "pix_fmt": v.get("pix_fmt"),
                         "field_order": v.get("field_order", "unknown"), "fps": str(rf),
                         "cfr": bool(rf and af and abs(float(rf) - float(af)) < 0.001), "sar": str(sar_f)}
    for a in auds:
        info["audio"].append({"index": a.get("index"), "codec": a.get("codec_name"),
                              "channels": a.get("channels"), "sample_rate": int(a["sample_rate"]) if str(a.get("sample_rate", "")).isdigit() else None})
    tc = None
    for st in streams:
        t = (st.get("tags") or {}).get("timecode")
        if t:
            tc = t
            break
    if not tc:
        tc = (fmt.get("tags") or {}).get("timecode")
    info["start_tc"] = tc
    info["tc_drop"] = bool(tc and ";" in tc)
    return info


IDET_RE = re.compile(r"Multi frame detection:\s*TFF:\s*(\d+)\s*BFF:\s*(\d+)\s*Progressive:\s*(\d+)\s*Undetermined:\s*(\d+)")


def detect_interlaced(path, duration, field_order):
    """idet over ~300 frames (from ~1/3 in for long files); falls back to field_order metadata."""
    s = get_settings()
    start = min(30.0, (duration or 0) / 3.0) if (duration or 0) > 60 else 0.0
    cmd = [s.ffmpeg, "-hide_banner", "-nostdin", "-y"]
    if start > 0:
        cmd += ["-ss", "%.3f" % start]
    cmd += ["-i", str(path), "-an", "-frames:v", "300", "-vf", "idet", "-f", "null", "-"]
    try:
        _, _, err = _run(cmd, 300)
    except ProbeError:
        err = ""
    best = None
    for m in IDET_RE.finditer(err):
        t, b, p, u = [int(x) for x in m.groups()]
        if best is None or t + b + p + u > best[0]:
            best = (t + b + p + u, t + b, p)
    if best and best[0] > 0:
        return best[1] > best[2]
    if field_order in ("tt", "bb", "tb", "bt"):
        return True
    if field_order == "progressive":
        return False
    return False


def tail_decode_errors(path, seconds=3):
    s = get_settings()
    rc, _, err = _run([s.ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", "-sseof", "-%d" % seconds,
                       "-i", str(path), "-f", "null", "-"], 300)
    errs = [l for l in err.splitlines() if l.strip()]
    return (rc != 0 or bool(errs)), "\n".join(errs[-3:])
