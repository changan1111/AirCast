"""Regression test for a real bug: when two unrelated recordings in the same series happen to
have overlapping timecode ranges (duplicate ingest, a recorder clock reset, a day-TC collision),
building a clip around one of them must never silently pull frames from the other. Found from a
customer screen recording where selecting In/Out on a market-footage recording exported a
completely unrelated press-conference recording instead, despite the editor correctly showing an
OVERLAP warning for that boundary. No database or ffmpeg needed: this works directly against the
pure functions in app.media.timeline and the restriction app.services_chains.plan now applies.
"""
from app.media import timeline as TL


def _tl_two_overlapping_chunks():
    """Two chunks whose frame ranges overlap by 100 frames, as build_timeline would report it
    (gap_frames < 0 at their boundary) -- standing in for two unrelated recordings that happen to
    share part of the same timecode range."""
    chunks = [
        {"index": 0, "file": "press_conference.mxf", "fps": "25", "n_frames": 600,
         "start": 1000, "end": 1600, "start_tc": "00:00:40:00", "drop": False},
        {"index": 1, "file": "market_footage.mxf", "fps": "25", "n_frames": 500,
         "start": 1500, "end": 2000, "start_tc": "00:01:00:00", "drop": False},
    ]
    boundaries = [{"between": (0, 1), "gap_frames": -100, "fps_equal": True}]
    return {"chunks": chunks, "boundaries": boundaries}


def test_unrestricted_search_can_pick_the_wrong_file():
    """Documents the bug as it existed: searching the full chunk list for whichever chunk's
    frame range contains the cursor finds the FIRST (overlap-only) match in list order, even
    when that is not the file the editor had open. This is what must never reach export."""
    tl = _tl_two_overlapping_chunks()
    # The market recording is chunk 1 (anchor); 1550 is inside BOTH chunks because they overlap.
    segs = TL.plan_clip(tl, 1550, 1560, allow_overlap=True)
    assert segs[0]["file"] == "press_conference.mxf"  # the wrong file, by list order alone


def test_restrict_to_anchor_run_prevents_the_wrong_file():
    """The actual fix: services_chains.plan() now calls TL.restrict(tl, lo, hi) first, where
    (lo, hi) is the anchor's own already-verified, gap-free run -- exactly what the editor's
    warnings describe. Planning against that restricted view can only ever use the anchor's own
    chunk, however many unrelated overlapping recordings exist elsewhere in the full candidate
    list."""
    tl = _tl_two_overlapping_chunks()
    anchor_run = (1, 1)  # market_footage.mxf is on its own on both sides (run = just itself)
    restricted = TL.restrict(tl, *anchor_run)
    segs = TL.plan_clip(restricted, 1550, 1560)
    assert len(segs) == 1
    assert segs[0]["file"] == "market_footage.mxf"


def test_restrict_still_raises_on_a_genuine_gap():
    """The fix must not weaken real gap detection: a selection that runs past the anchor's own
    run still fails loudly instead of silently reaching into the wider candidate list."""
    tl = _tl_two_overlapping_chunks()
    restricted = TL.restrict(tl, 1, 1)
    try:
        TL.plan_clip(restricted, 1550, 2100)  # past end=2000, no further chunks in the restricted view
        assert False, "expected a MissingChunkError"
    except TL.MissingChunkError:
        pass
