"""Planning for chunk previews: which part of a recording to build, and what to merge with what is already there."""

GAP_S = 120        # parts closer than this are joined into one chunk
MAX_S = 20 * 60    # longest single chunk
TOTAL_S = 30 * 60  # most chunk video kept for one recording


def plan(n_frames, fps, w0, w1, existing, gap_s=GAP_S, max_s=MAX_S, total_s=TOTAL_S):
    """existing: [(id, start_frame, n_frames, status)] for this recording (queued/processing/ready, same source file).
    Returns {"action": "covered"|"pending", "chunk_id"} when the range is already there (or being made),
    or {"action": "build", "start", "end", "merge_ids"}: build [start, end) and replace the ready chunks in merge_ids. Raises ValueError with a plain message."""
    w0, w1 = max(0, int(w0)), min(int(n_frames), int(w1))
    if w1 - w0 < 2:
        raise ValueError("that range is outside this recording")
    if (w1 - w0) / fps > max_s:
        raise ValueError("that is more than %d minutes; open the full recording instead" % (max_s // 60))
    for cid, st, n, status in existing:
        if st <= w0 and st + n >= w1:
            return {"action": "covered" if status == "ready" else "pending", "chunk_id": cid}
    gap = int(gap_s * fps)
    lo, hi, merge = w0, w1, []
    changed = True
    while changed:
        changed = False
        for cid, st, n, status in existing:
            if cid in merge or status != "ready":
                continue
            if st <= hi + gap and st + n >= lo - gap and (max(hi, st + n) - min(lo, st)) / fps <= max_s:
                lo, hi = min(lo, st), max(hi, st + n)
                merge.append(cid)
                changed = True
    kept = sum(n for cid, st, n, status in existing if cid not in merge)
    if (kept + hi - lo) / fps > total_s:
        raise ValueError("a lot of this recording is already loaded; load the full recording instead")
    return {"action": "build", "start": lo, "end": hi, "merge_ids": merge}
