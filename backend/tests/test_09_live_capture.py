"""Live capture of a growing file: pure helpers, and REAL FFmpeg runs that follow a file while it is being written
and cut an instant clip from the capture (every frame checked against the frame number painted into the picture)."""
import os
import shutil
import subprocess
import tempfile
import threading
import time
from fractions import Fraction

from app.media import livepreview as LP


def test_parse_list_and_viewable_range():
    segs = LP.parse_list("seg_00000.mp4,0.000000,4.000000\nseg_00001.mp4,4.000000,8.040000\ngarbage\n../evil.mp4,0,1\n")
    assert [s["name"] for s in segs] == ["seg_00000.mp4", "seg_00001.mp4"] and LP.viewable_until(segs) == 8.04
    assert LP.viewable_until([]) == 0.0 and LP.parse_list(None) == []


def test_timecode_of_a_preview_position():
    assert LP.tc_at("10:00:00:00", Fraction(25), 61.2) == "10:01:01:05"
    assert LP.tc_at("23:59:59:00", Fraction(25), 2) == "00:00:01:00"            # passes midnight
    assert LP.tc_at(None, Fraction(25), 5) is None and LP.tc_at("bad", Fraction(25), 5) is None


def test_command_follows_the_file_and_never_seeks():
    cmd = LP.build_cmd("ffmpeg", "/nas/a.mxf", "/data/live/7", seg_s=4, idle_s=60, height=360)
    assert cmd[cmd.index("-follow") + 1] == "1" and cmd[cmd.index("-rw_timeout") + 1] == "60000000"
    assert "-ss" not in cmd and cmd[cmd.index("-i") + 1] == "file:/nas/a.mxf"          # sequential read from the start: no seek
    assert cmd[-1].endswith("seg_%05d.mp4") and "+live" in cmd


def _code(f):
    """Frame number from the grey bands of a 320x180 gray picture: left band = N % 16, right band = N // 16 (flat, 16 levels apart)."""
    W = 320

    def band(x0, x1):
        t = n = 0
        for y in range(40, 140, 10):
            for x in range(x0, x1, 10):
                t += f[y * W + x]
                n += 1
        return round((t / n - 8) / 16)
    return band(180, 300) * 16 + band(20, 140) % 16


def _decode_codes(ffmpeg, path):
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-vf", "scale=320:180,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    return [_code(raw[i:i + 57600]) for i in range(0, len(raw) - 57599, 57600)]


def _make_source(path, closed):
    geq = "color=c=black:s=320x180:r=25,format=gray,geq=lum='if(lt(X\\,160)\\,mod(N\\,16)*16+8\\,floor(N/16)*16+8)'"
    gop = ["-flags", "+cgop", "-sc_threshold", "1000000000"] if closed else []
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", geq, "-t", "10", "-c:v", "mpeg2video", "-b:v", "6M", "-g", "12", "-bf", "2"] + gop +
                   ["-pix_fmt", "yuv422p", "-f", "mxf", path], check=True)


def _roundtrip(mode, closed):
    """The whole instant-clip path on a REAL growing file: follow it, count frames, join the covering parts, cut with the normal export
    command, and check the picture of every frame of the clip is the frame that was asked for."""
    from app.media import clipper
    from app.media.ffrun import ffmpeg_version_major_minor
    ver = ffmpeg_version_major_minor("ffmpeg")
    work = tempfile.mkdtemp(prefix="aircast_instant_")
    full, live = os.path.join(work, "full.mxf"), os.path.join(work, "live", "live.mxf")
    os.makedirs(os.path.dirname(live))
    _make_source(full, closed)
    data = open(full, "rb").read()
    step = max(1, len(data) // 100)

    def writer():
        with open(live, "wb", buffering=0) as f:
            for i in range(0, len(data), step):
                f.write(data[i:i + step])
                time.sleep(0.1)
    t = threading.Thread(target=writer)
    t.start()
    while not os.path.exists(live) or os.path.getsize(live) == 0:
        time.sleep(0.1)
    head = None
    while head is None:                                           # the header is written first
        head = LP.probe_header("ffprobe", live)
        time.sleep(0.2)
    out = os.path.join(work, "out")
    os.makedirs(os.path.join(out, "cap"))
    subprocess.run(LP.build_cmd("ffmpeg", live, out, seg_s=2, idle_s=4, height=180, audio=False, ffver=ver, crf=14, mode=mode), check=False, timeout=120)
    t.join()
    table = LP.update_frames(out, "ffprobe", mode)
    assert LP.captured_frames(table) == 250, LP.captured_frames(table)           # every frame once: no duplicates, none dropped
    if mode == "copy":
        assert all(a == b for a, b in (LP.verify_copy("ffprobe", os.path.join(out, x["name"])) for x in table["segments"]))
    plan = LP.plan_clip(table, 60, 110)
    ext, fmt = ("mkv", "matroska") if mode == "copy" else ("mp4", "mp4")
    lst, cat = os.path.join(work, "list.txt"), os.path.join(work, "cat." + ext)
    open(lst, "w").write(LP.concat_list([os.path.join(out, n) for n in plan["names"]]))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-f", fmt, cat], check=True)
    info = LP.mezz_info({"mode": mode, "info": head["info"], "fps": head["fps"], "mezz": {"width": 320, "height": 180, "audio": False}})
    cmd, total, _ = clipper.build_export_cmd("ffmpeg", ver, [{"src": cat, "info": info, "in_frame": plan["in_local"], "n_frames": plan["n"]}],
                                             os.path.join(work, "clip.mp4"), "landscape", "h264", 0.5, "input", "auto", 48000, 18, "veryfast", out_format="mp4")
    subprocess.run(cmd, check=True)
    codes = _decode_codes("ffmpeg", os.path.join(work, "clip.mp4"))
    assert total == 50 and codes == list(range(60, 110)), codes
    try:
        LP.plan_clip(table, 200, 300)
        assert False
    except LP.NotCaptured:
        pass
    shutil.rmtree(work, ignore_errors=True)


def test_instant_clip_from_the_reencoded_capture_is_frame_exact():
    if shutil.which("ffmpeg"):
        _roundtrip("transcode", closed=False)


def test_instant_clip_from_the_ORIGINAL_picture_copy_is_frame_exact():
    if shutil.which("ffmpeg"):
        _roundtrip("copy", closed=True)


def test_copy_mode_detects_open_gop_streams_that_would_lose_frames():
    if not shutil.which("ffmpeg"):
        return
    from app.media.ffrun import ffmpeg_version_major_minor
    ver = ffmpeg_version_major_minor("ffmpeg")
    work = tempfile.mkdtemp(prefix="aircast_gop_")
    res = {}
    for name, closed in (("open", False), ("closed", True)):
        src = os.path.join(work, name + ".mxf")
        _make_source(src, closed)
        out = os.path.join(work, name)
        os.makedirs(os.path.join(out, "cap"))
        subprocess.run(LP.build_cmd("ffmpeg", src, out, seg_s=2, idle_s=2, height=180, audio=False, ffver=ver, mode="copy"), check=False, timeout=120)
        table = LP.update_frames(out, "ffprobe", "copy")
        res[name] = [LP.verify_copy("ffprobe", os.path.join(out, x["name"])) for x in table["segments"]]
    assert all(a == b for a, b in res["closed"]), res["closed"]                       # closed GOP: copy is exact
    assert any(a != b for a, b in res["open"][1:]), res["open"]                       # open GOP: frames would be lost, so auto mode re-encodes
    shutil.rmtree(work, ignore_errors=True)


def test_clip_planning_over_the_frame_table():
    table = {"segments": [{"name": "seg_00000.mp4", "start_frame": 0, "n_frames": 50}, {"name": "seg_00001.mp4", "start_frame": 50, "n_frames": 50},
                          {"name": "seg_00002.mp4", "start_frame": 100, "n_frames": 49}]}
    assert LP.captured_frames(table) == 149
    p = LP.plan_clip(table, 40, 60)
    assert p == {"names": ["seg_00000.mp4", "seg_00001.mp4"], "in_local": 40, "n": 20}
    assert LP.plan_clip(table, 100, 149)["names"] == ["seg_00002.mp4"]
    for a, b in ((0, 150), (-1, 5), (5, 5)):
        try:
            LP.plan_clip(table, a, b)
            assert False
        except (LP.NotCaptured, ValueError):
            pass
    assert LP.concat_list(["/a/b.mp4", "/c/it's.mp4"]) == "file '/a/b.mp4'\nfile '/c/it'\\''s.mp4'\n"


def pts_gaps(path):
    """Frame times that are not exactly one frame after the previous one (a held or skipped beat in playback)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    t = sorted(float(x) for x in r.stdout.split())
    return [(round(b, 3), round(b - a, 3)) for a, b in zip(t, t[1:]) if abs((b - a) - 0.04) > 0.0005]
