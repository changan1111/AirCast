"""Joining several In/Out pieces into one clip. Pure logic (no database, no ffmpeg) so it can be tested alone.

Each piece is planned on its own timeline first (so a piece that crosses a chunk boundary is still checked for gaps).
Here the planned segments of all pieces are joined in the order the editor gave them.
"""
from fractions import Fraction


class PieceError(ValueError):
    pass


def combine(plans, fps_list, max_pieces, max_frames):
    """plans: list (one per piece) of segment lists as returned by services_chains.plan().
    fps_list: Fraction frame rate of each piece's recording.
    Returns (segments, total_frames). Raises PieceError with a message an editor can act on."""
    if not plans:
        raise PieceError("add at least one piece")
    if len(plans) != len(fps_list):
        raise PieceError("internal error: piece/frame-rate mismatch")
    if len(plans) > max_pieces:
        raise PieceError("too many pieces (%d). The limit is %d" % (len(plans), max_pieces))
    base = Fraction(fps_list[0])
    for i, f in enumerate(fps_list[1:], start=2):
        if Fraction(f) != base:
            raise PieceError("piece %d has frame rate %s but piece 1 has %s. All pieces of one clip must share the frame rate"
                             % (i, float(f), float(base)))
    segs, total = [], 0
    for i, p in enumerate(plans, start=1):
        if not p:
            raise PieceError("piece %d is empty" % i)
        n = sum(int(s["n_frames"]) for s in p)
        if n < 1:
            raise PieceError("piece %d has no frames" % i)
        segs.extend(p)
        total += n
    if total > max_frames:
        raise PieceError("the joined clip is longer than the allowed maximum")
    return segs, total
