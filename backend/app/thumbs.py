"""Thumbnails: auto candidates, exact-frame pick, safe upload processing (JPEG, cover-fit, size-capped)."""
import os
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageOps

from .branding import BrandingError, sniff_image
from .config import get_settings

SIZES = {"landscape": (1280, 720), "vertical": (720, 1280), "square": (720, 720)}


def thumb_dir(export_id):
    d = get_settings().thumbs_dir / str(export_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def candidate_positions(main_start, n_main, k=5):
    return [main_start + int((n_main - 1) * (i + 0.5) / k) for i in range(k)]


def extract_frame(export_path, index, fps, dest, preset):
    s = get_settings()
    w, h = SIZES[preset]
    t = max(Fraction(0), Fraction(index) / Fraction(fps) - Fraction(1, 2000))
    r = subprocess.run([s.ffmpeg, "-hide_banner", "-nostdin", "-y", "-ss", "%.6f" % float(t), "-i", str(export_path), "-an",
                        "-frames:v", "1", "-vf", "scale=%d:%d:flags=lanczos" % (w, h), "-q:v", "2", str(dest)],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if r.returncode != 0 or not Path(dest).exists():
        raise BrandingError("could not extract frame %d" % index)
    return dest


def generate_candidates(export_id, export_path, fps, preset, main_start, n_main):
    d = thumb_dir(export_id)
    out = []
    for i, pos in enumerate(candidate_positions(main_start, n_main)):
        p = d / ("cand_%d.jpg" % (i + 1))
        extract_frame(export_path, pos, fps, p, preset)
        out.append({"index": i + 1, "frame": pos})
    return out


def set_current_from(src, export_id):
    dest = thumb_dir(export_id) / "current.jpg"
    tmp = dest.with_suffix(".tmp")
    shutil.copyfile(str(src), str(tmp))
    os.replace(str(tmp), str(dest))
    return dest


def from_upload(src, preset, dest):
    """Validate an uploaded image, crop-to-fill the preset's aspect, scale, save as JPEG under the size cap."""
    s = get_settings()
    if os.path.getsize(src) > s.max_thumb_mb * 1024 * 1024:
        raise BrandingError("image larger than %d MB" % s.max_thumb_mb)
    fmt, (w, h) = sniff_image(src)
    if fmt not in ("PNG", "JPEG", "WEBP"):
        raise BrandingError("thumbnail must be PNG, JPEG or WebP")
    if w < 320 or h < 180 or w > 8000 or h > 8000:
        raise BrandingError("image dimensions must be between 320x180 and 8000x8000")
    tw, th = SIZES[preset]
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")      # applies orientation, drops all metadata on save
        im = ImageOps.fit(im, (tw, th), method=Image.LANCZOS, centering=(0.5, 0.5))
        for q in (90, 85, 80, 72, 64, 55):
            im.save(dest, "JPEG", quality=q, optimize=True, progressive=True)
            if os.path.getsize(dest) <= s.thumb_max_bytes:
                break
        else:
            raise BrandingError("could not compress the image under %d bytes" % s.thumb_max_bytes)
    return {"source_size": [w, h], "stored_size": [tw, th], "aspect_cropped": abs((w / h) - (tw / th)) > 0.02}
