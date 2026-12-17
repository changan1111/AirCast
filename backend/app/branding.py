"""Optional branding: channel logo, intro/outro clips, lower-third title graphic, templates.

Design notes
* Branding is never mandatory. An export without a template is byte-for-byte the Phase 1 pipeline.
* Lower-thirds are rendered here as RGBA PNG with Pillow + raqm (correct Tamil shaping) and overlaid by FFmpeg.
  FFmpeg's drawtext was tested on the target build and mis-rendered Tamil vowel signs, so it is NOT used.
* A render uses a FROZEN snapshot of the template (asset hashes, style, text) stored on the export.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import logging as _logging

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError
from PIL import features as _pil_features

from .config import get_settings
from .media import clipper
from .media.ffrun import ffmpeg_version_major_minor, run_ffmpeg

POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right")
LT_POSITIONS = ("bottom-left", "bottom-center", "top-left")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_LT = {"enabled": True, "start_s": 1.0, "duration_s": 5.0, "position": "bottom-left", "font_size_pct": 4.2,
              "text_color": "#ffffff", "box_color": "#c8102e", "box_opacity": 0.88, "padding_pct": 1.6,
              "margin_pct": 4.0, "vertical_extra_bottom_pct": 10.0, "max_width_pct": 84.0, "accent_color": "#ffffff"}
MAX_TEXT = 160


class BrandingError(ValueError):
    pass


# ----------------------------------------------------------------------------- config validation
def _num(v, name, lo, hi, default=None):
    if v is None:
        if default is None:
            raise BrandingError("%s is required" % name)
        return default
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise BrandingError("%s must be a number" % name)
    if not (lo <= x <= hi):
        raise BrandingError("%s must be between %s and %s" % (name, lo, hi))
    return x


def validate_config(cfg, assets):
    """cfg: raw template config. assets: {id: asset_row}. Returns a normalised copy or raises BrandingError."""
    if not isinstance(cfg, dict):
        raise BrandingError("config must be an object")
    out = {}
    lg = cfg.get("logo")
    if lg:
        a = assets.get(int(lg.get("asset_id", 0)))
        if not a or a["kind"] != "logo":
            raise BrandingError("logo.asset_id must reference a logo asset")
        pos = lg.get("position", "top-right")
        if pos not in POSITIONS:
            raise BrandingError("logo.position must be one of %s" % ", ".join(POSITIONS))
        out["logo"] = {"asset_id": a["id"], "position": pos, "width_pct": _num(lg.get("width_pct"), "logo.width_pct", 3, 40, 12),
                       "margin_pct": _num(lg.get("margin_pct"), "logo.margin_pct", 0, 15, 3),
                       "opacity": _num(lg.get("opacity"), "logo.opacity", 0.1, 1.0, 1.0)}
    for kind in ("intro", "outro"):
        sec = cfg.get(kind) or {}
        norm = {}
        for preset in ("landscape", "vertical", "square"):
            aid = sec.get(preset)
            if aid in (None, "", 0):
                continue
            a = assets.get(int(aid))
            if not a or a["kind"] != kind:
                raise BrandingError("%s.%s must reference an %s asset" % (kind, preset, kind))
            norm[preset] = a["id"]
        if norm:
            out[kind] = norm
    lt = cfg.get("lower_third")
    if lt is not None:
        n = dict(DEFAULT_LT)
        n["enabled"] = bool(lt.get("enabled", True))
        n["start_s"] = _num(lt.get("start_s"), "lower_third.start_s", 0, 60, DEFAULT_LT["start_s"])
        n["duration_s"] = _num(lt.get("duration_s"), "lower_third.duration_s", 1, 30, DEFAULT_LT["duration_s"])
        n["position"] = lt.get("position", DEFAULT_LT["position"])
        if n["position"] not in LT_POSITIONS:
            raise BrandingError("lower_third.position must be one of %s" % ", ".join(LT_POSITIONS))
        for k, lo, hi in (("font_size_pct", 2, 9), ("box_opacity", 0, 1), ("padding_pct", 0.5, 5), ("margin_pct", 1, 15),
                          ("vertical_extra_bottom_pct", 0, 30), ("max_width_pct", 40, 95)):
            n[k] = _num(lt.get(k), "lower_third." + k, lo, hi, DEFAULT_LT[k])
        for k in ("text_color", "box_color", "accent_color"):
            v = lt.get(k, DEFAULT_LT[k])
            if not HEX.match(str(v)):
                raise BrandingError("lower_third.%s must be a #RRGGBB colour" % k)
            n[k] = v
        out["lower_third"] = n
    return out


# ----------------------------------------------------------------------------- snapshot for an export
def resolve(c, template, preset, lower_third_text):
    """Frozen snapshot used by the worker (assets by sha256 + path). template: DB row or None."""
    if template is None:
        return None
    cfg = template["config"]
    ids = set()
    for sec in ("logo",):
        if cfg.get(sec):
            ids.add(cfg[sec]["asset_id"])
    for kind in ("intro", "outro"):
        if cfg.get(kind, {}).get(preset):
            ids.add(cfg[kind][preset])
    rows = {}
    if ids:
        for r in c.execute("SELECT * FROM branding_assets WHERE id = ANY(%s)", (list(ids),)).fetchall():
            rows[r["id"]] = r
    snap = {"template_id": template["id"], "template_name": template["name"], "template_version": template["version"],
            "logo": None, "lower_third": None, "intro": None, "outro": None}
    def asset(aid):
        r = rows.get(aid)
        if not r or r["deleted_at"]:
            raise BrandingError("template uses an asset that was deleted; edit the template")
        return {"asset_id": r["id"], "sha256": r["sha256"], "path": r["path"], "has_audio": r["has_audio"],
                "duration_s": r["duration_s"], "width": r["width"], "height": r["height"]}
    if cfg.get("logo"):
        snap["logo"] = dict(cfg["logo"], **{k: v for k, v in asset(cfg["logo"]["asset_id"]).items() if k in ("sha256", "path")})
    for kind in ("intro", "outro"):
        aid = cfg.get(kind, {}).get(preset)
        if aid:
            snap[kind] = asset(aid)
    lt = cfg.get("lower_third")
    text = (lower_third_text or "").strip()
    if lt and lt.get("enabled", True) and text:
        snap["lower_third"] = dict(lt, text=text)
    if not any(snap[k] for k in ("logo", "lower_third", "intro", "outro")):
        return None
    return snap


def snapshot_fingerprint(snap):
    if not snap:
        return ""
    clean = json.loads(json.dumps(snap, sort_keys=True))
    for k in ("logo", "intro", "outro"):
        if clean.get(k):
            clean[k].pop("path", None)
    return hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()[:16]


# ----------------------------------------------------------------------------- lower-third rendering
def _is_tamil(ch):
    o = ord(ch)
    return 0x0B80 <= o <= 0x0BFF or o in (0x200C, 0x200D)


def _runs(text):
    runs, cur, tam = [], "", None
    for ch in text:
        t = _is_tamil(ch) if not ch.isspace() else tam
        if t is None:
            t = False
        if tam is None or t == tam:
            cur += ch
            tam = t
        else:
            runs.append((cur, tam))
            cur, tam = ch, t
    if cur:
        runs.append((cur, bool(tam)))
    return runs


_shaping_warned = False


def _font(path, size):
    global _shaping_warned
    try:
        return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)
    except Exception:
        if not _shaping_warned and not _pil_features.check("raqm"):
            _shaping_warned = True
            _logging.getLogger("aircast.branding").warning(
                "Raqm text shaping is NOT available (FriBiDi missing): Tamil text will be drawn with broken vowel signs. "
                "On Windows the bundled backend/app/vendor/win64/fribidi-0.dll should be picked up automatically; see its README.txt.")
        return ImageFont.truetype(path, size)


def _text_width(text, fonts):
    return sum(fonts[1 if tam else 0].getlength(r) for r, tam in _runs(text))


def _wrap(text, fonts, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if cur and _text_width(t, fonts) > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines[:3]


def _hex(c, a=255):
    c = c.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a)


def render_lower_third(text, style, out_w, out_h, dest, vertical=False):
    """Writes an RGBA PNG; returns (x, y, w, h) placement on the output frame."""
    s = get_settings()
    text = " ".join((text or "").split())[:MAX_TEXT]
    if not text:
        raise BrandingError("lower-third text is empty")
    size = max(14, int(out_h * style["font_size_pct"] / 100.0 * (0.62 if vertical else 1.0)))
    fonts = (_font(s.font_latin, size), _font(s.font_tamil, size))
    pad = int(out_w * style["padding_pct"] / 100.0)
    max_w = int(out_w * style["max_width_pct"] / 100.0) - 2 * pad
    lines = _wrap(text, fonts, max_w)
    asc = max(f.getmetrics()[0] for f in fonts)
    desc = max(f.getmetrics()[1] for f in fonts)
    lh = int((asc + desc) * 1.12)
    tw = int(max(_text_width(l, fonts) for l in lines))
    accent = max(4, size // 7)
    w, h = tw + 2 * pad + accent, lh * len(lines) + 2 * pad
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w - 1, h - 1], fill=_hex(style["box_color"], int(255 * style["box_opacity"])))
    d.rectangle([0, 0, accent - 1, h - 1], fill=_hex(style["accent_color"]))
    y = pad + 0
    for line in lines:
        x = accent + pad
        base = y + asc
        for run, tam in _runs(line):
            f = fonts[1 if tam else 0]
            d.text((x, base), run, font=f, fill=_hex(style["text_color"]), anchor="ls")
            x += f.getlength(run)
        y += lh
    im.save(dest, "PNG")
    m = int(out_w * style["margin_pct"] / 100.0)
    extra = int(out_h * style["vertical_extra_bottom_pct"] / 100.0) if vertical else 0
    pos = style["position"]
    px = m if pos in ("bottom-left", "top-left") else (out_w - w) // 2
    py = m if pos == "top-left" else out_h - h - m - extra
    return px, py, w, h


def _wrap_all(text, fonts, max_w):
    """Greedy word wrap that keeps every word (unlike _wrap, which keeps 3 lines for a lower-third)."""
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if cur and _text_width(t, fonts) > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines


def render_text_block(lines, w, h, dest, bg_color="#5b2fd1", bg_color2=None, align="center"):
    """The text row of a stacked export: a w x h picture (solid or vertical-gradient background) with one or more lines of text.
    lines = [{'text', 'color' (#rrggbb), 'size' (relative, 1 = normal)}]. Every line keeps its own colour and its size relative to the others;
    the whole block is shrunk together until it fits (Tamil shaped with raqm, like the lower-third). Returns the base font size used (0 = no text)."""
    s = get_settings()
    items = []
    for ln in lines or []:
        t = " ".join(str(ln.get("text", "")).split())[:160]
        if t:
            items.append((t, _hex(ln.get("color") or "#ffffff")[:3], min(3.0, max(0.4, float(ln.get("size") or 1)))))
    top, bot = _hex(bg_color)[:3], _hex(bg_color2 or bg_color)[:3]
    im = Image.new("RGB", (w, h), top)
    d = ImageDraw.Draw(im)
    if bg_color2 and bg_color2 != bg_color:
        for y in range(h):
            f = y / max(1, h - 1)
            d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * f) for i in range(3)))
    size = 0
    if items:
        padx, pady = int(w * 0.05), int(h * 0.10)
        size = int(h * 0.45 / max(r for _, _, r in items))
        while True:
            laid, total, fits = [], 0, True
            for t, col, rel in items:
                px = max(8, int(size * rel))
                fonts = (_font(s.font_latin, px), _font(s.font_tamil, px))
                asc = max(f.getmetrics()[0] for f in fonts)
                desc = max(f.getmetrics()[1] for f in fonts)
                lh = int((asc + desc) * 1.12)
                for seg in _wrap_all(t, fonts, w - 2 * padx):
                    wd = _text_width(seg, fonts)
                    fits = fits and wd <= w - 2 * padx
                    laid.append((seg, col, fonts, lh, asc, desc, wd))
                    total += lh
            if (fits and total <= h - 2 * pady) or size <= 8:
                break
            size = max(8, int(size * 0.93))
        y = (h - total) // 2
        for seg, col, fonts, lh, asc, desc, wd in laid:
            x = padx if align == "left" else (w - padx - wd if align == "right" else (w - wd) / 2)
            base = y + (lh - (asc + desc)) // 2 + asc
            for run, tam in _runs(seg):
                f = fonts[1 if tam else 0]
                d.text((x, base), run, font=f, fill=col, anchor="ls")
                x += f.getlength(run)
            y += lh
    im.save(dest, "PNG")
    return size


def render_text_band(text, w, h, dest, text_color="#ffffff", bg_color="#5b2fd1", bg_color2=None):
    """One style for the whole text (kept for callers that have plain text)."""
    return render_text_block([{"text": text, "color": text_color, "size": 1}], w, h, dest, bg_color, bg_color2)


# ----------------------------------------------------------------------------- uploads
def sniff_image(path):
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            return im.format, im.size
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        raise BrandingError("file is not a valid image")


def process_logo(src, dest_png):
    """Validate and re-encode as PNG (drops metadata/animation). Returns (w, h)."""
    s = get_settings()
    if os.path.getsize(src) > s.max_logo_mb * 1024 * 1024:
        raise BrandingError("logo larger than %d MB" % s.max_logo_mb)
    fmt, (w, h) = sniff_image(src)
    if fmt not in ("PNG", "JPEG", "WEBP"):
        raise BrandingError("logo must be PNG, JPEG or WebP")
    if w > 4000 or h > 4000 or w < 16 or h < 16:
        raise BrandingError("logo dimensions must be between 16 and 4000 px")
    with Image.open(src) as im:
        im = im.convert("RGBA")
        im.save(dest_png, "PNG")
    return w, h


def inspect_video(path):
    s = get_settings()
    p = subprocess.run([s.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if p.returncode != 0:
        raise BrandingError("not a readable video file")
    j = json.loads(p.stdout or b"{}")
    v = next((x for x in j.get("streams", []) if x.get("codec_type") == "video"), None)
    if not v:
        raise BrandingError("no video stream")
    dur = float(j.get("format", {}).get("duration") or 0)
    if dur < 0.5 or dur > s.max_intro_seconds:
        raise BrandingError("duration must be between 0.5 and %.0f seconds" % s.max_intro_seconds)
    if int(v.get("width") or 0) < 64 or int(v.get("height") or 0) < 64:
        raise BrandingError("video too small")
    has_audio = any(x.get("codec_type") == "audio" for x in j.get("streams", []))
    return {"width": v["width"], "height": v["height"], "duration_s": dur, "has_audio": has_audio}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# ----------------------------------------------------------------------------- intro/outro frame measurement
def measure_clip_frames(path, w, h, fps):
    """Exact frame count of an intro/outro after conversion to the output size/rate (cached)."""
    s = get_settings()
    key = hashlib.sha256(("%s|%d|%d|%s" % (sha256_file(path), w, h, fps)).encode()).hexdigest()[:20]
    cache = s.branding_dir / "cache" / (key + ".json")
    if cache.exists():
        return json.load(open(cache))["frames"]
    chain = clipper.media_clip_filters(w, h, fps)
    cmd = [s.ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(path), "-vf", chain, "-an", "-f", "null", "-"]
    r = run_ffmpeg(cmd, None)
    if r.rc != 0 or r.frames <= 0:
        raise BrandingError("could not measure intro/outro: %s" % (r.err_tail or "")[-200:])
    json.dump({"frames": r.frames}, open(cache, "w"))
    return r.frames
