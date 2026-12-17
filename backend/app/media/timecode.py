"""Frame-accurate timecode maths. Edit points are INTEGER FRAMES; fps is a Fraction.

Drop-frame (DF) exists only for 30000/1001 and 60000/1001. DF is a *label*;
the frame number is the truth.
"""
import re
from fractions import Fraction

TC_RE = re.compile(r"^\s*(\d{1,2}):(\d{2}):(\d{2})([:;.,])(\d{2,3})\s*$")


def nominal(fps):
    return int(round(float(fps)))


def drop_capable(fps):
    return Fraction(fps) in (Fraction(30000, 1001), Fraction(60000, 1001))


def parse_tc(tc):
    m = TC_RE.match(tc)
    if not m:
        raise ValueError("bad timecode: %r" % tc)
    h, mi, s, sep, f = m.groups()
    return int(h), int(mi), int(s), int(f), (sep == ";")


def tc_to_frames(tc, fps, drop=None):
    """Timecode label -> frames since 00:00:00:00 (same day)."""
    fps = Fraction(fps)
    h, m, s, f, df = parse_tc(tc)
    if drop is None:
        drop = df
    nom = nominal(fps)
    if f >= nom:
        raise ValueError("frame field %d >= nominal fps %d" % (f, nom))
    if drop:
        if not drop_capable(fps):
            raise ValueError("drop-frame is only valid for 29.97/59.94")
        d = nom // 15
        if s == 0 and (m % 10) != 0 and f < d:
            raise ValueError("invalid drop-frame label %s" % tc)
        total_min = 60 * h + m
        return (h * 3600 + m * 60 + s) * nom + f - d * (total_min - total_min // 10)
    return (h * 3600 + m * 60 + s) * nom + f


def frames_to_tc(n, fps, drop=False):
    fps = Fraction(fps)
    nom = nominal(fps)
    n = int(n)
    if drop:
        if not drop_capable(fps):
            raise ValueError("drop-frame is only valid for 29.97/59.94")
        d = nom // 15
        per10 = nom * 600 - d * 9
        permin = nom * 60 - d
        big, rem = divmod(n, per10)
        n += d * 9 * big + (d * ((rem - d) // permin) if rem >= d else 0)
    f = n % nom
    s = (n // nom) % 60
    m = (n // (nom * 60)) % 60
    h = (n // (nom * 3600)) % 24
    return "%02d:%02d:%02d%s%02d" % (h, m, s, ";" if drop else ":", f)


def frames_per_day(fps, drop=False):
    nom = nominal(fps)
    base = nom * 86400
    if drop:
        d = nom // 15
        base -= d * (1440 - 144)
    return base


def seconds_to_frame(seconds, fps):
    """Round-to-nearest conversion for UI-entered seconds (Fraction/float/str)."""
    return int(round(Fraction(seconds).limit_denominator(1000000) * Fraction(fps)))


def frame_to_seconds(n, fps):
    return Fraction(int(n)) / Fraction(fps)


def unwrap_day(start_frames, prev_end_frames, fps, drop=False):
    """If a chunk's TC wrapped past 24h, add a day so the timeline stays monotonic."""
    day = frames_per_day(fps, drop)
    while start_frames < prev_end_frames - day // 2:
        start_frames += day
    return start_frames
