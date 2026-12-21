"""Thumbnail strip: planning and building (no database)."""
import shutil
import subprocess
import time

import pytest

from app.media import strip as ST


def test_plan_limits_tiles_and_interval():
    assert ST.plan(0) == (0, 0)
    assert ST.plan(60) == (5, 12)                      # short file: a picture every 5 s
    iv, n = ST.plan(30 * 60)
    assert n <= ST.MAX_TILES and iv * n >= 30 * 60 - iv
    iv, n = ST.plan(4 * 3600)
    assert n <= ST.MAX_TILES and iv >= 96              # 4 hours: about every 96 s


def test_tile_time_stays_inside_the_file():
    iv, n = ST.plan(62.0)
    assert all(0 <= ST.tile_time(i, iv, 62.0) <= 61.5 for i in range(n))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_builds_every_tile(tmp_path):
    src = tmp_path / "s.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-t", "40",
                    "-c:v", "libx264", "-g", "25", str(src)], check=True)
    t0 = time.time()
    r = ST.status("ffmpeg", src, 7, 1, 40.0, tmp_path)
    while r["status"] != "ready" and time.time() - t0 < 60:
        time.sleep(0.3)
        r = ST.status("ffmpeg", src, 7, 1, 40.0, tmp_path)
    assert r["status"] == "ready" and r["count"] == 8 and r["have"] == list(range(8))
    assert ST.tile_path(ST.strip_dir(tmp_path, 7, 1), 0).is_file()


def test_level_mapping():
    assert ST.level("-inf") == 0 and ST.level("-90") == 0 and ST.level("0") == 255 and ST.level("-30") == 128 and ST.level("junk") == 0


def _wait_wave(src, tmp_path, rid):
    t0 = time.time()
    r = ST.wave_status("ffmpeg", src, rid, 1, tmp_path)
    while r["status"] == "building" and time.time() - t0 < 60:
        time.sleep(0.3)
        r = ST.wave_status("ffmpeg", src, rid, 1, tmp_path)
    return r


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_waveform_shows_speech_and_silence(tmp_path):
    src = tmp_path / "a.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=25:d=10", "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=5",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=5", "-filter_complex", "[1][2]concat=n=2:v=0:a=1[a]", "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-c:a", "aac", str(src)], check=True)
    r = _wait_wave(src, tmp_path, 11)
    assert r["status"] == "ready" and len(r["values"]) in (10, 11)
    assert min(r["values"][:4]) > 100 and max(r["values"][6:9]) < 10          # loud first half, silent second half


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_waveform_file_without_audio(tmp_path):
    src = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=25:d=3", "-c:v", "libx264", str(src)], check=True)
    assert _wait_wave(src, tmp_path, 12)["status"] == "none"


def test_skim_ranges_cover_the_file_in_whole_seconds():
    assert ST.skim_ranges(0) == []
    assert ST.skim_ranges(10, 8) == [(0, 10)]                      # short: not split
    r = ST.skim_ranges(1000, 8)
    assert len(r) == 8 and r[0][0] == 0 and all(a == b[0] + b[1] for b, a in zip(r, [x[0] for x in r[1:]]))
    assert r[-1][0] + r[-1][1] >= 1000 and all(isinstance(x[0], int) and isinstance(x[1], int) for x in r)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_skim_builds_one_video_with_the_whole_length(tmp_path):
    src = tmp_path / "s.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-t", "50", "-c:v", "libx264", "-g", "25", str(src)], check=True)
    t0 = time.time()
    r = ST.skim_status("ffmpeg", src, 21, 1, 50.0, tmp_path)
    while r["status"] == "building" and time.time() - t0 < 120:
        time.sleep(0.5)
        r = ST.skim_status("ffmpeg", src, 21, 1, 50.0, tmp_path)
    assert r["status"] == "ready"
    f = ST.skim_file(ST.strip_dir(tmp_path, 21, 1))
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=height,codec_type:format=duration", "-of", "json", str(f)], capture_output=True, text=True).stdout
    j = __import__("json").loads(out)
    assert abs(float(j["format"]["duration"]) - 50.0) < 1.0 and j["streams"][0]["height"] == 160


def test_build_order_is_coarse_to_fine_and_complete():
    o = ST.build_order(12)
    assert o[:3] == [0, 8, 4] and sorted(o) == list(range(12)) and len(o) == len(set(o))
    assert ST.build_order(1) == [0] and ST.build_order(0) == [] and sorted(ST.build_order(150)) == list(range(150))


def test_finished_tiles_ignores_temporary_files(tmp_path):
    for n in ("0.jpg", "8.jpg", "4.tmp.jpg", "meta.json", "x.jpg"):
        (tmp_path / n).write_bytes(b"x")
    assert ST.finished_tiles(tmp_path) == [0, 8] and ST.finished_tiles(tmp_path / "none") == []


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_strip_reports_finished_tiles_while_building(tmp_path):
    src = tmp_path / "s.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25", "-t", "60", "-c:v", "libx264", "-g", "25", str(src)], check=True)
    seen, t0 = [], time.time()
    r = ST.status("ffmpeg", src, 31, 1, 60.0, tmp_path)
    while r["status"] == "building" and time.time() - t0 < 60:
        assert r["count"] == 12 and r["done"] == len(r["have"])
        seen.append(r["done"])
        time.sleep(0.05)
        r = ST.status("ffmpeg", src, 31, 1, 60.0, tmp_path)
    assert r["status"] == "ready" and r["have"] == list(range(12)) and seen == sorted(seen)


def test_background_ffmpeg_is_capped_and_waits_for_previews(monkeypatch):
    import threading
    state = {"now": 0, "max": 0}
    lock = threading.Lock()

    class R:
        returncode = 0

    def fake_run(cmd, **kw):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return R()
    monkeypatch.setattr(ST.subprocess, "run", fake_run)
    ST.configure(3, 0)
    ths = [threading.Thread(target=ST._run, args=(["x"],)) for _ in range(12)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert state["max"] == 3
    monkeypatch.setattr(ST, "YIELD_POLL_S", 0.01)
    calls = []
    waits = iter([True, True, True, False])
    ST._run(["x"], lambda: calls.append(1) or next(waits))
    assert len(calls) == 4                                    # it asked until no preview was waiting, then ran
    ST.configure(3, 10)


def test_expire_removes_old_and_orphan_folders_but_not_busy_ones(tmp_path):
    root = tmp_path / "strip"
    names = ["1-g1", "2-g1", "3-g1", "4-g1"]
    for n in names:
        (root / n).mkdir(parents=True)
        (root / n / "0.jpg").write_bytes(b"x")
    old = time.time() - 30 * 86400
    os = __import__("os")
    for n in ("1-g1", "3-g1", "4-g1"):
        os.utime(str(root / n), (old, old))
    ST._building[(3, 1)] = {}
    try:
        assert ST.expire(tmp_path, 14, live_ids={1, 2, 3}) == 2          # 1 is old; 4 is old and its recording is gone; 3 is old but being built; 2 is new
    finally:
        ST._building.pop((3, 1), None)
    assert sorted(p.name for p in root.iterdir()) == ["2-g1", "3-g1"]
    assert ST.expire(tmp_path, 0) == 0
