"""Parallel preview build: splitting, command shape, exactness against the single-process build, and the safe fallback (no database)."""
import json
import re
import shutil
import subprocess

import pytest

from app.media import clipper, parproxy as PP
from app.media.ffrun import FFResult, run_ffmpeg

INFO = {"video": {"fps": "25/1", "width": 640, "height": 360, "sar": "1", "codec": "mpeg2video"}, "audio": [{"channels": 2}], "interlaced": False}
HAVE = bool(shutil.which("ffmpeg"))


def test_split_whole_frames_last_part_open_ended():
    assert PP.split(1000, 25, 4) == [(0, 1000)] or len(PP.split(1000, 25, 4)) == 1     # 40 s: too short to split
    r = PP.split(25 * 600, 25, 4)
    assert [a for a, _ in r] == [0, 3750, 7500, 11250] and [n for _, n in r] == [3750, 3750, 3750, None]
    r = PP.split(30000 * 7 // 1001 * 100, 30000 / 1001, 8)            # 29.97 fps: every boundary is a whole frame number
    assert all(isinstance(a, int) for a, _ in r) and r[-1][1] is None
    assert PP.split(25 * 130, 25, 8)[-1][1] is None and len(PP.split(25 * 130, 25, 8)) == 2    # parts are never shorter than 60 s


def test_worth_it_only_for_long_recordings_with_workers():
    assert not PP.worth_it(25 * 600, 25, 1) and not PP.worth_it(25 * 100, 25, 4) and PP.worth_it(25 * 600, 25, 4) and not PP.worth_it(None, 25, 4)


def test_part_command_seeks_before_the_first_frame_and_trims_by_count():
    c = PP.part_cmd("ffmpeg", (7, 0), "in.mxf", "o.mkv", INFO, 3750, 3750, 540, 26, "veryfast", "auto")
    s = " ".join(map(str, c))
    ss = float(c[c.index("-ss") + 1])
    assert ss < (3750 - 4) / 25 and ss > (3750 - 5) / 25 - 0.01          # a few frames BEFORE the part, never after
    assert "trim=start_frame=4:end_frame=3754" in s and "pcm_s16le" in s and "-f matroska" in s
    last = " ".join(map(str, PP.part_cmd("ffmpeg", (7, 0), "in.mxf", "o.mkv", INFO, 7500, None, 540, 26, "veryfast", "auto")))
    assert "trim=start_frame=4:end_frame=%d" % (4 + PP.OPEN_END) in last


@pytest.mark.skipif(not HAVE, reason="ffmpeg not installed")
def test_parallel_equals_single_process(tmp_path):
    src = tmp_path / "s.mxf"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-t", "130", "-c:v", "mpeg2video", "-b:v", "6M", "-g", "12", "-c:a", "pcm_s16le", "-f", "mxf", str(src)], check=True)
    n = 3250
    ver = (7, 0)
    out = tmp_path / "par.mp4"
    r = PP.build("ffmpeg", "ffprobe", ver, src, out, INFO, n, tmp_path, "t", 2, 180, 30, "ultrafast", "auto")
    assert r is not None and r.frames == n and out.exists()
    seq = tmp_path / "seq.mp4"
    assert run_ffmpeg(clipper.build_proxy_cmd("ffmpeg", ver, str(src), seq, INFO, 180, 30, "auto", preset="ultrafast"), n).frames == n
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(seq), "-i", str(out), "-lavfi", "psnr=stats_file=%s" % (tmp_path / "p.log"), "-f", "null", "-"], check=True)
    vals = [100.0 if m.group(1) == "inf" else float(m.group(1)) for m in re.finditer(r"psnr_avg:(\S+)", (tmp_path / "p.log").read_text())]
    assert len(vals) == n and min(vals) > 35            # a frame shifted by one against a moving test picture would fall far below this
    dur = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(out)], capture_output=True, text=True).stdout)
    d = {s["codec_type"]: float(s["duration"]) for s in dur["streams"]}
    assert abs(d["video"] - d["audio"]) < 0.1 and abs(d["video"] - 130) < 0.1
    assert not (tmp_path / "par_t").exists()               # temp parts removed


@pytest.mark.skipif(not HAVE, reason="ffmpeg not installed")
def test_wrong_part_count_falls_back(tmp_path, monkeypatch):
    src = tmp_path / "s.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25", "-t", "125", "-c:v", "libx264", "-g", "25", str(src)], check=True)
    real = PP.run_ffmpeg

    def lying(cmd, total, cb=None, cancel=None, **kw):
        r = real(cmd, total, cb, cancel, **kw)
        return FFResult(r.rc, r.err_tail, r.frames + 1, r.cancelled, r.elapsed)       # every part reports one frame too many
    monkeypatch.setattr(PP, "run_ffmpeg", lying)
    msgs = []
    info = dict(INFO, video=dict(INFO["video"], width=320, height=180, codec="h264"), audio=[])
    assert PP.build("ffmpeg", "ffprobe", (7, 0), src, tmp_path / "o.mp4", info, 3125, tmp_path, "f", 2, 90, 30, "ultrafast", "auto", log=msgs.append) is None
    assert msgs and "single-process" in msgs[0] and not (tmp_path / "o.mp4").exists() and not (tmp_path / "par_f").exists()
