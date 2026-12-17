"""Logical timeline over consecutive recording chunks (seed of the Phase 1 module).

Works in 'TC space' (frames from timecode). Refuses to build a clip across a
gap/overlap/missing chunk instead of silently producing an incomplete clip.
"""
from fractions import Fraction

from . import timecode as T


class ChunkGapError(Exception):
    pass


class MissingChunkError(ChunkGapError):
    pass


def build_timeline(chunks):
    """chunks: list of dict(file, fps(str|Fraction), n_frames, start_tc(str|None), drop(bool)).

    Returns dict(chunks=[...], boundaries=[...]) with per-boundary gap_frames:
      0 -> continuous, >0 -> frames missing, <0 -> overlap, None -> unverifiable.
    """
    out, bounds = [], []
    prev_end = None
    for i, c in enumerate(chunks):
        fps = Fraction(c["fps"])
        n = int(c["n_frames"])
        start = None
        if c.get("start_tc"):
            start = T.tc_to_frames(c["start_tc"], fps, c.get("drop"))
            if prev_end is not None:
                start = T.unwrap_day(start, prev_end, fps, bool(c.get("drop")))
        row = {"index": i, "file": c["file"], "fps": str(fps), "n_frames": n,
               "start": start, "end": (start + n) if start is not None else None,
               "start_tc": c.get("start_tc"), "drop": bool(c.get("drop"))}
        if i > 0:
            p = out[-1]
            gap = None
            if p["end"] is not None and start is not None and Fraction(p["fps"]) == fps:
                gap = start - p["end"]
            bounds.append({"between": (i - 1, i), "gap_frames": gap,
                           "fps_equal": Fraction(p["fps"]) == fps})
        out.append(row)
        prev_end = row["end"]
    return {"chunks": out, "boundaries": bounds}


def describe_boundary(b, fps):
    g = b["gap_frames"]
    if g is None:
        return "unverifiable (missing timecode or fps differs)"
    if g == 0:
        return "continuous"
    secs = float(abs(g) / Fraction(fps))
    return ("GAP of %d frames (%.2fs)" % (g, secs)) if g > 0 else \
           ("OVERLAP of %d frames (%.2fs)" % (-g, secs))


def restrict(tl, lo, hi):
    """The verified, gap-free run [lo, hi] only, re-indexed from 0. Used so a clip can never be built
    from a chunk outside the run the editor already checked and showed warnings for \u2014 even if some
    other, unrelated recording elsewhere in the wider candidate list happens to share an overlapping
    timecode range. Without this, plan_clip searches the full chunk list and can silently pick the
    wrong recording's frames when two unrelated files have colliding timecodes."""
    chunks = [dict(c, index=i) for i, c in enumerate(tl["chunks"][lo:hi + 1])]
    bounds = tl["boundaries"][lo:hi]
    return {"chunks": chunks, "boundaries": bounds}


def plan_clip(tl, tc_in, tc_out_excl, allow_unverified=False, allow_overlap=False):
    """Plan segments for [tc_in, tc_out_excl) in TC-space frames.

    Returns list of dict(chunk, file, local_in, n_frames).
    Raises MissingChunkError / ChunkGapError instead of returning a partial clip.
    """
    chunks, bounds = tl["chunks"], tl["boundaries"]
    segs, cursor = [], tc_in
    if tc_out_excl <= tc_in:
        raise ValueError("out must be after in")
    for c in chunks:
        if c["start"] is None:
            raise ChunkGapError("chunk %s has no timecode; cannot place it on the timeline" % c["file"])
    first = chunks[0]["start"]
    if tc_in < first:
        raise MissingChunkError("selection starts before the first available chunk")
    for i, c in enumerate(chunks):
        if cursor >= tc_out_excl:
            break
        if not (c["start"] <= cursor < c["end"]):
            continue
        take_end = min(tc_out_excl, c["end"])
        segs.append({"chunk": i, "file": c["file"], "local_in": cursor - c["start"],
                     "n_frames": take_end - cursor})
        cursor = take_end
        if cursor < tc_out_excl:
            if i + 1 >= len(chunks):
                raise MissingChunkError("selection runs past the last available chunk")
            b = bounds[i]
            g = b["gap_frames"]
            if g is None and not allow_unverified:
                raise ChunkGapError("continuity between chunk %d and %d is unverifiable" % (i, i + 1))
            if g is not None and g > 0:
                raise MissingChunkError("missing %d frames between chunk %d and %d" % (g, i, i + 1))
            if g is not None and g < 0:
                if not allow_overlap:
                    raise ChunkGapError("chunks %d and %d overlap by %d frames" % (i, i + 1, -g))
                cursor = chunks[i + 1]["start"] + (cursor - chunks[i + 1]["start"])
    if cursor < tc_out_excl:
        raise MissingChunkError("selection not fully covered by available chunks")
    return segs
