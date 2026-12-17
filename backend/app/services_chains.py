"""Logical timeline over consecutive chunks, built from COMPLETE recordings in the database."""
from fractions import Fraction

from .media import timecode as T
from .media import timeline as TL

CANDIDATE_WINDOW_H = 8


def rec_fps(r):
    return Fraction(r["fps_num"], r["fps_den"])


def _chunk(r):
    return {"file": r["id"], "fps": str(rec_fps(r)), "n_frames": int(r["n_frames"]),
            "start_tc": r["start_tc"], "drop": bool(r["tc_drop"])}


def candidates(c, anchor):
    """COMPLETE recordings in the same series with the same frame rate near the anchor, ordered by close time."""
    rows = c.execute(
        "SELECT * FROM recordings WHERE series_key=%s AND state='COMPLETE' AND fps_num=%s AND fps_den=%s "
        "AND n_frames IS NOT NULL AND recorded_at BETWEEN %s::timestamptz - make_interval(hours => %s) "
        "AND %s::timestamptz + make_interval(hours => %s) ORDER BY recorded_at, id",
        (anchor["series_key"], anchor["fps_num"], anchor["fps_den"], anchor["recorded_at"], CANDIDATE_WINDOW_H,
         anchor["recorded_at"], CANDIDATE_WINDOW_H)).fetchall()
    return rows


def build(c, anchor):
    """Returns dict(rows, tl, anchor_index, run=(lo,hi)) or a single-chunk fallback when TC is unusable."""
    if anchor["state"] != "COMPLETE" or not anchor["n_frames"]:
        raise ValueError("recording is not complete")
    rows = candidates(c, anchor)
    # Chunks without timecode cannot be placed or verified: they stand alone.
    if not anchor["start_tc"]:
        rows = [anchor]
    else:
        rows = [r for r in rows if r["start_tc"]]
    tl = TL.build_timeline([_chunk(r) for r in rows]) if all(r["start_tc"] for r in rows) else None
    if tl is None:          # anchor without TC: file-relative timeline starting at frame 0
        tl = {"chunks": [{"index": 0, "file": anchor["id"], "fps": str(rec_fps(anchor)), "n_frames": int(anchor["n_frames"]),
                          "start": 0, "end": int(anchor["n_frames"]), "start_tc": None, "drop": False}],
              "boundaries": []}
    idx = next(i for i, ch in enumerate(tl["chunks"]) if ch["file"] == anchor["id"])
    lo = hi = idx
    while lo > 0 and tl["boundaries"][lo - 1]["gap_frames"] == 0:
        lo -= 1
    while hi < len(tl["chunks"]) - 1 and tl["boundaries"][hi]["gap_frames"] == 0:
        hi += 1
    by_id = {r["id"]: r for r in rows} if tl["chunks"][0]["start_tc"] else {anchor["id"]: anchor}
    return {"rows": by_id, "tl": tl, "anchor_index": idx, "run": (lo, hi)}


def describe(ctx):
    """JSON for the editor: the continuous run + warnings about neighbouring discontinuities."""
    tl, (lo, hi) = ctx["tl"], ctx["run"]
    chunks = []
    for ch in tl["chunks"][lo:hi + 1]:
        r = ctx["rows"][ch["file"]]
        chunks.append({"recording_id": r["id"], "filename": r["filename"], "start": ch["start"], "end": ch["end"],
                       "n_frames": ch["n_frames"], "start_tc": r["start_tc"], "generation": r["generation"],
                       "proxy_status": r["proxy_status"], "frames_exact": r["n_frames_source"] == "decoded"})
    warnings = []
    if lo > 0:
        b = tl["boundaries"][lo - 1]
        warnings.append({"side": "before", "recording_id": tl["chunks"][lo - 1]["file"],
                         "message": TL.describe_boundary(b, tl["chunks"][lo]["fps"]), "gap_frames": b["gap_frames"]})
    if hi < len(tl["chunks"]) - 1:
        b = tl["boundaries"][hi]
        warnings.append({"side": "after", "recording_id": tl["chunks"][hi + 1]["file"],
                         "message": TL.describe_boundary(b, tl["chunks"][hi]["fps"]), "gap_frames": b["gap_frames"]})
    first = ctx["rows"][tl["chunks"][lo]["file"]]
    sar = Fraction(first["sar"] or "1")
    return {"width": first["width"], "height": first["height"], "sar": str(sar),
            "display_aspect": float(first["width"] * sar / first["height"]),
            "fps_num": first["fps_num"], "fps_den": first["fps_den"], "tc_drop": bool(first["tc_drop"]),
            "has_timecode": bool(first["start_tc"]), "start": tl["chunks"][lo]["start"],
            "end": tl["chunks"][hi]["end"], "chunks": chunks, "warnings": warnings,
            "frames_per_day": T.frames_per_day(rec_fps(first), bool(first["tc_drop"]))}


def plan(ctx, in_frame, out_frame_excl):
    """Segments for [in, out), restricted to the anchor's already-verified continuous run.
    Deliberately never looks past ctx["run"] into the wider candidate list: an unrelated
    recording elsewhere in that list can have a timecode range that overlaps the anchor's by
    coincidence (duplicate ingest, a clock reset), and searching the full list there would risk
    silently pulling frames from the wrong recording. Raises TL.ChunkGapError (including
    MissingChunkError) instead of producing a partial clip, or a clip from the wrong file."""
    lo, hi = ctx["run"]
    segs = TL.plan_clip(TL.restrict(ctx["tl"], lo, hi), in_frame, out_frame_excl)
    out = []
    for s in segs:
        r = ctx["rows"][s["file"]]
        out.append({"recording_id": r["id"], "generation": r["generation"], "rel_path": r["rel_path"],
                    "local_in": int(s["local_in"]), "n_frames": int(s["n_frames"])})
    return out
