"""Independent check of the first and last exported frame against the PROXY (a separate decode path)."""
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from .clipper import vertical_crop_expr
import re

PSNR_RE = re.compile(r"average:([\d.]+|inf)")


def _run(cmd, timeout=300):
    return subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, timeout=timeout)


def _psnr(ffmpeg, a, b):
    r = _run([ffmpeg, "-hide_banner", "-nostdin", "-i", a, "-i", b, "-lavfi", "psnr", "-f", "null", "-"])
    m = PSNR_RE.search(r.stderr.decode("utf-8", "replace"))
    if not m:
        return None
    return 99.0 if m.group(1) == "inf" else float(m.group(1))


def _proxy_frames(ffmpeg, proxy, idx, fps, vf_tail, outdir, tag, by_index=False):
    """Frames idx-1, idx, idx+1 from the proxy by accurate seek. Returns {offset: path}.
    by_index: the reference file's timestamps are not trustworthy (joined live-capture parts), so pick the frames by their COUNT from the start."""
    first = max(0, idx - 1)
    t = max(Fraction(0), Fraction(first) / fps - Fraction(1, 2000))
    pat = str(outdir / (tag + "_%d.png"))
    if by_index:
        _run([ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", proxy, "-an", "-vf", "select='between(n\\,%d\\,%d)',%s" % (first, first + 2, vf_tail),
              "-fps_mode", "passthrough", "-frames:v", "3", pat])
    else:
        _run([ffmpeg, "-hide_banner", "-nostdin", "-y", "-ss", "%.6f" % float(t), "-i", proxy, "-an",
              "-frames:v", "3", "-vf", vf_tail, "-fps_mode", "passthrough", pat])
    out = {}
    for k in range(3):
        p = outdir / (tag + "_%d.png" % (k + 1))
        if p.exists():
            out[first + k - idx] = p
    return out


def _export_frame(ffmpeg, export_path, index, fps, dest):
    """Exact frame `index` of the exported MP4 by accurate seek (CFR, regular GOP)."""
    t = max(Fraction(0), Fraction(index) / fps - Fraction(1, 2000))
    _run([ffmpeg, "-hide_banner", "-nostdin", "-y", "-ss", "%.6f" % float(t), "-i", export_path, "-an",
          "-frames:v", "1", str(dest)])
    return dest.exists()


def verify_edges(ffmpeg, export_path, fps, preset, crop_pos, first_ref, last_ref, size, first_pos=0, last_pos=None):
    """Compare the first and last CLIP frame of an export (positions inside the output, i.e. after any intro)
    against the proxy (an independent decode path). first_ref/last_ref: {'proxy','idx','fps'} or None.
    Returns {'first': {...}, 'last': {...}}: ok True / False / None (inconclusive)."""
    res = {}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        w, h = size
        for label, ref, pos in (("first", first_ref, first_pos), ("last", last_ref, last_pos)):
            if not ref or pos is None:
                res[label] = {"ok": None, "note": "no proxy reference"}
                continue
            ex = td / (label + "_export.png")
            if not _export_frame(ffmpeg, export_path, pos, fps, ex):
                res[label] = {"ok": False, "note": "could not decode exported frame %d" % pos}
                continue
            vf = []
            if preset in ("vertical", "square"):
                vf += [vertical_crop_expr(crop_pos, "1" if preset == "square" else "9/16")]
            vf += ["scale=%d:%d:flags=bicubic" % (w, h)]
            cand = _proxy_frames(ffmpeg, ref["proxy"], ref["idx"], ref["fps"], ",".join(vf), td, label, bool(ref.get("by_index")))
            ps = {}
            for off, p in cand.items():
                v = _psnr(ffmpeg, str(ex), str(p))
                if v is not None:
                    ps[off] = v
            if 0 not in ps:
                res[label] = {"ok": None, "note": "proxy reference frame unavailable", "psnr": ps}
                continue
            srt = sorted(ps.values(), reverse=True)
            margin = srt[0] - srt[1] if len(srt) > 1 else 99.0
            best = max(ps, key=lambda k: ps[k])
            ambiguous = margin < 0.3
            res[label] = {"ok": (best == 0) if not ambiguous else None, "best_offset": best,
                          "ambiguous": ambiguous, "margin_db": round(margin, 2),
                          "psnr": {str(k): round(v, 2) for k, v in ps.items()}}
    return res
