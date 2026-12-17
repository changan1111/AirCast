"""Turn the timecodes typed for a growing recording into absolute frame numbers once the finished file is known. Pure logic."""
from . import timecode as T


class PendingError(ValueError):
    pass


def resolve_range(start_tc, fps, drop, n_frames, in_tc, out_tc, until_end):
    """Returns (in_frame, out_frame_exclusive) in the same absolute timecode-space the editor uses.
    In must lie inside this recording. Out may lie beyond its end (the clip then continues into the next chunk, which the normal
    planner checks). A recording that runs past midnight is handled: a timecode earlier than the start belongs to the next day."""
    if not start_tc:
        raise PendingError("the finished recording has no start timecode, so timecodes cannot be resolved")
    try:
        start = T.tc_to_frames(start_tc, fps, drop)
        day = T.frames_per_day(fps, drop)
        i = T.tc_to_frames(in_tc, fps, drop)
        if i < start:
            i += day
        if until_end:
            o = start + int(n_frames)
        else:
            o = T.tc_to_frames(out_tc, fps, drop) + 1
            while o <= i:
                o += day
    except (ValueError, TypeError) as e:
        raise PendingError("a timecode is not valid for this recording (%s)" % e)
    if not (start <= i < start + int(n_frames)):
        raise PendingError("the In point %s is not inside this recording (it runs %s for %d frames)" % (in_tc, start_tc, n_frames))
    if o <= i:
        raise PendingError("Out must be after In")
    return i, o
