"""Using a finished live capture as the recording's preview: exact when it is safe, declined (not an error) when anything does not add up (no database)."""
import json
import os
import shutil
import subprocess
import time
from fractions import Fraction

import pytest

from app.media import livepreview as LP, promote as PR

HAVE = bool(shutil.which("ffmpeg"))
N = 25 * 60      # 60 s at 25 fps
pytestmark = pytest.mark.skipif(not HAVE, reason="ffmpeg not installed")


@pytest.fixture(scope="module", params=["transcode", "copy"])
def capture(request, tmp_path_factory):
    d = tmp_path_factory.mktemp("cap_" + request.param)
    src = d / "s.mxf"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-t", "60", "-c:v", "mpeg2video", "-b:v", "6M", "-g", "12", "-c:a", "pcm_s16le", "-f", "mxf", str(src)], check=True)
    out = d / "live"
    (out / "cap").mkdir(parents=True)
    subprocess.run(LP.build_cmd("ffmpeg", src, out, 4, 2, 240, ffver=(7, 0), crf=28, mode=request.param), capture_output=True, timeout=300)   # ends 2 s after the end of the file
    LP.update_frames(out, "ffprobe", request.param)
    json.dump({"mode": request.param, "ended_at": time.time(), "src_size": src.stat().st_size}, open(out / "meta.json", "w"))
    return out, {"size_bytes": src.stat().st_size, "n_frames": N}


def _copy(capture, tmp_path):
    out, rec = capture
    dst = tmp_path / "live"
    shutil.copytree(str(out), str(dst))
    return dst, dict(rec)


def test_promotes_with_exact_frames_and_times(capture, tmp_path):
    out, rec = capture
    dst = tmp_path / "p.mp4"
    assert PR.promote("ffmpeg", "ffprobe", out, rec, Fraction(25), dst, tmp_path, "t") == N
    off, err, n = PR.time_error("ffprobe", dst, 25)
    assert n == N and abs(off) < 0.001 and err < 0.001            # first picture at 0, frame k at k/25
    assert not (tmp_path / "promote_t").exists()


def test_declines_when_the_capture_did_not_finish(capture, tmp_path):
    d, rec = _copy(capture, tmp_path)
    m = json.load(open(d / "meta.json")); m.pop("ended_at"); json.dump(m, open(d / "meta.json", "w"))
    with pytest.raises(PR.Skip, match="did not finish"):
        PR.plan(d, "ffprobe", rec)


def test_declines_when_the_file_changed_afterwards(capture, tmp_path):
    d, rec = _copy(capture, tmp_path)
    rec["size_bytes"] += 1
    with pytest.raises(PR.Skip, match="changed after"):
        PR.plan(d, "ffprobe", rec)


def test_declines_when_frame_counts_differ(capture, tmp_path):
    d, rec = _copy(capture, tmp_path)
    rec["n_frames"] = N + 1
    with pytest.raises(PR.Skip, match="holds"):
        PR.plan(d, "ffprobe", rec)


def test_declines_when_a_part_is_missing(capture, tmp_path):
    d, rec = _copy(capture, tmp_path)
    os.remove(d / "seg_00003.mp4")
    with pytest.raises(PR.Skip, match="missing"):
        PR.plan(d, "ffprobe", rec)


def test_declines_without_any_capture(tmp_path):
    with pytest.raises(PR.Skip, match="no capture"):
        PR.plan(tmp_path / "nothing", "ffprobe", {"size_bytes": 1, "n_frames": 1})


def test_concat_text_gives_every_part_its_true_length():
    t = PR.concat_text([("/a/seg_00000.mp4", 100), ("/a/seg_00001.mp4", 120)], Fraction(30000, 1001), lead=0.08)
    assert "duration %.9f" % (100 * 1001 / 30000 + 0.08) in t and "duration %.9f" % (120 * 1001 / 30000) in t
