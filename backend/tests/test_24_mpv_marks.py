"""mpv In/Out marks: the pure rules (path mapping, traversal, time -> frame, exclusive end). No database, no server."""
from fractions import Fraction

import pytest

from app.media import mpvmarks as MM

F25 = Fraction(25)
F2997 = Fraction(30000, 1001)
ROOT = "/Volumes/INGEST"


# ---------------------------------------------------------------- path mapping
def test_windows_drive_maps_to_the_server_root_case_and_slash_insensitive():
    maps = MM.parse_mappings(r"Z:\recordings=/Volumes/nas/recordings")
    assert MM.map_path(r"Z:\recordings\2026\a.mxf", maps) == "/Volumes/nas/recordings/2026/a.mxf"
    assert MM.map_path("z:/Recordings/2026/a.mxf", maps) == "/Volumes/nas/recordings/2026/a.mxf"
    assert MM.map_path(r"Z:\recordingsX\a.mxf", maps) is None            # a different folder that merely starts the same
    assert MM.map_path(r"Y:\recordings\a.mxf", maps) is None


def test_mac_prefix_maps_and_does_not_match_a_sibling_folder():
    maps = MM.parse_mappings("/Volumes/INGEST=/Volumes/nas/ingest")
    assert MM.map_path("/Volumes/INGEST/day1/a.mxf", maps) == "/Volumes/nas/ingest/day1/a.mxf"
    assert MM.map_path("/Volumes/INGEST2/a.mxf", maps) is None


def test_mapping_text_accepts_semicolons_comments_and_rejects_garbage():
    maps = MM.parse_mappings("# comment\nZ:\\=/n/a ; /Volumes/X=/n/b\n")
    assert maps == [("Z:\\", "/n/a"), ("/Volumes/X", "/n/b")]
    with pytest.raises(MM.MarkError):
        MM.parse_mappings("no equals sign here")


def test_candidates_server_path_relative_path_and_server_side_mapping():
    assert MM.candidate_rel_paths(ROOT + "/chunks/a.mxf", ROOT) == ["chunks/a.mxf"]
    assert MM.candidate_rel_paths("chunks/a.mxf", ROOT) == ["chunks/a.mxf"]                 # the PC already stripped its NAS folder
    assert MM.candidate_rel_paths(r"Z:\chunks\a.mxf", ROOT, r"Z:\=" + ROOT) == ["chunks/a.mxf"]
    assert MM.candidate_rel_paths(ROOT + "//chunks/./a.mxf", ROOT) == ["chunks/a.mxf"]


@pytest.mark.parametrize("bad", [
    ROOT + "/../etc/passwd", "../x.mxf", "chunks/../../x.mxf", ROOT + "/chunks/..", r"..\x.mxf", "/etc/passwd", "/Volumes/INGESTX/a.mxf",
    ROOT, ROOT + "/", "", "   ", "a\x00b.mxf", r"Z:\other\a.mxf",
])
def test_unsafe_or_foreign_paths_are_refused(bad):
    with pytest.raises(MM.MarkError):
        MM.candidate_rel_paths(bad, ROOT)


def test_server_mapping_that_escapes_the_root_is_refused():
    with pytest.raises(MM.MarkError):
        MM.candidate_rel_paths(r"Z:\a.mxf", ROOT, r"Z:\=/etc")


# ---------------------------------------------------------------- time -> frame
def test_first_included_frame_and_exclusive_end():
    # frames 10..19 included: In = time of frame 10, Out = time of the LAST included frame (19)
    assert MM.convert_piece(10 / 25, 19 / 25, F25, 1000) == (10, 20)
    assert MM.convert_piece(0.0, 0.0, F25, 1000) == (0, 1)             # one frame
    assert MM.convert_piece(0.0, 999 / 25, F25, 1000) == (0, 1000)     # up to the very last frame of the file


def test_float_noise_does_not_move_the_frame():
    for k in (1, 7, 100, 4321, 89999):
        t = k * 1001 / 30000                       # time of frame k at 29.97
        assert MM.time_to_frame(t, F2997) == k
        assert MM.time_to_frame(t + 1e-7, F2997) == k and MM.time_to_frame(t - 1e-7, F2997) == k
    assert MM.time_to_frame(0.0399999999, F25) == 1


def test_out_before_in_and_past_the_end_are_refused_in_plain_words():
    with pytest.raises(MM.MarkError, match="Out is before In"):
        MM.convert_piece(2.0, 1.0, F25, 1000)
    with pytest.raises(MM.MarkError, match="past the end"):
        MM.convert_piece(1.0, 40.0, F25, 1000)                         # frame 1000 does not exist in a 1000-frame file
    with pytest.raises(MM.MarkError, match="past the end"):
        MM.convert_piece(0.0, 1000 / 25, F25, 1000)
    with pytest.raises(MM.MarkError, match="before the start"):
        MM.convert_piece(-0.1, 1.0, F25, 1000)
    for bad in (None, "1.0", float("nan"), float("inf"), True):
        with pytest.raises(MM.MarkError, match="not a number"):
            MM.convert_piece(bad, 1.0, F25, 1000)


def test_convert_pieces_names_the_bad_piece_and_enforces_the_limit():
    ok = [{"in_time": 0.0, "out_time": 1.0}, {"in_time": 2.0, "out_time": 3.0}]
    assert MM.convert_pieces(ok, F25, 1000) == [(0, 26), (50, 76)]
    assert MM.convert_pieces([], F25, 1000) == [] and MM.convert_pieces(None, F25, 1000) == []
    with pytest.raises(MM.MarkError, match="piece 2: Out is before In"):
        MM.convert_pieces([ok[0], {"in_time": 3.0, "out_time": 2.0}], F25, 1000)
    with pytest.raises(MM.MarkError, match="piece 1"):
        MM.convert_pieces(["x"], F25, 1000)
    many = [{"in_time": 0.0, "out_time": 1.0}] * MM.MAX_STAGED
    assert len(MM.convert_pieces(many, F25, 1000)) == 50
    with pytest.raises(MM.MarkError, match="too many"):
        MM.convert_pieces(many + [many[0]], F25, 1000)


def test_pieces_may_overlap_and_keep_the_order_sent():
    got = MM.convert_pieces([{"in_time": 2.0, "out_time": 4.0}, {"in_time": 1.0, "out_time": 3.0}], F25, 1000)
    assert got == [(50, 101), (25, 76)]


# ---------------------------------------------------------------- frame-rate check and file-type gate
def test_frame_rate_mismatch_only_beyond_the_tolerance():
    assert not MM.fps_mismatch(25.0, F25) and not MM.fps_mismatch(29.97, F2997) and not MM.fps_mismatch(29.970029, F2997)
    assert MM.fps_mismatch(29.97, F25) and MM.fps_mismatch(50.0, F25)
    assert not MM.fps_mismatch(None, F25) and not MM.fps_mismatch(0, F25) and not MM.fps_mismatch("x", F25)


def test_refused_file_types():
    assert MM.accuracy_allowed("mpeg2video", ".mxf", "")
    assert not MM.accuracy_allowed("hevc", ".mp4", "mp4:hevc")
    assert MM.accuracy_allowed("h264", ".mp4", "mp4:hevc")
    assert not MM.accuracy_allowed("mpeg2video", ".mxf", "*")
