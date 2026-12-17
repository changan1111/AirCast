"""Stacked 9:16 export: layout maths and the real ffmpeg composition on synthetic clips (no database needed)."""
import json
import shutil
import subprocess
from fractions import Fraction

import pytest

from app.media import stacked as STK

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")
VER = (6, 1)


def info(w, h, fps, audio=True):
    return {"video": {"fps": fps, "width": w, "height": h, "sar": "1"}, "audio": [{"channels": 2}] if audio else [], "interlaced": False}


# ---------------------------------------------------------------- pure logic
def test_band_heights_are_even_and_fill_the_frame():
    for top, txt in ((30, 20), (33.3, 17.7), (45, 10), (12.5, 40)):
        t, x, b = STK.band_heights(top, txt)
        assert t % 2 == 0 and x % 2 == 0 and b % 2 == 0 and t + x + b == STK.H


def test_a_band_that_would_be_too_small_is_refused():
    with pytest.raises(STK.StackError):
        STK.band_heights(75, 45)         # leaves no bottom band
    with pytest.raises(STK.StackError):
        STK.band_heights(10, 2)          # text row too small (a headline strip needs at least ~4 %)
    assert STK.band_heights(34, 4)[1] >= STK.MIN_TEXT_BAND           # a slim one-line strip is allowed


def test_the_longer_clip_sets_the_length_at_clip_a_rate():
    assert STK.total_frames(75, Fraction(25), 125, Fraction(25)) == (125, 125)
    assert STK.total_frames(200, Fraction(25), 50, Fraction(25)) == (200, 50)
    total, nb = STK.total_frames(75, Fraction(25), 100, Fraction(30000, 1001))      # 100 frames at 29.97 = 3.337 s = 83 frames at 25
    assert (total, nb) == (83, 83)


def test_inset_leaves_a_margin_for_the_blur_and_is_bounded():
    assert STK.inset_px(650, 0) == 0
    m = STK.inset_px(650, 5)
    assert m > 0 and m % 2 == 0 and abs(m - 650 * 0.05) <= 2
    assert STK.inset_px(200, 20) <= (200 - 64) // 2           # never shrinks the picture below ~64 px
    flt = ";".join(STK.band_filters("[x]", "t", 1080, 650, "fit", inset=m))
    assert "scale=%d:%d:force_original_aspect_ratio=decrease" % (1080 - 2 * m, 650 - 2 * m) in flt


def test_fit_keeps_whole_picture_and_fill_crops():
    fit = ";".join(STK.band_filters("[x]", "t", 1080, 960, "fit"))
    fill = ";".join(STK.band_filters("[x]", "t", 1080, 960, "fill", 0.25, 0.75))
    assert "boxblur" in fit and "overlay" in fit and "force_original_aspect_ratio=decrease" in fit
    assert "crop=1080:960" in fill and "0.2500" in fill and "0.7500" in fill and "boxblur" not in fill
    with pytest.raises(STK.StackError):
        STK.band_filters("[x]", "t", 1080, 960, "stretch")


# ---------------------------------------------------------------- real ffmpeg
@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("stk")

    def mk(name, src, fps, dur, tone=None):
        args = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "%s:r=%s:d=%s" % (src, fps, dur)]
        if tone:
            args += ["-f", "lavfi", "-i", "sine=f=%d:d=%s" % (tone, dur), "-shortest", "-c:a", "aac"]
        args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(d / name)]
        subprocess.run(args, check=True)
        return str(d / name)
    m = {"A": mk("A.mp4", "testsrc2=s=640x360", "25", 3, 440),            # landscape, 75 frames, with sound
         "B": mk("B.mp4", "testsrc=s=360x640", "25", 5, 880),             # portrait, 125 frames, with sound
         "B30": mk("B30.mp4", "testsrc=s=360x640", "30000/1001", 5),      # other frame rate, no sound
         "dir": d}
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x5b2fd1:s=1080x384", "-frames:v", "1", str(d / "txt.png")], check=True)
    return m


def run(media, name, a, b, stack, branding=None):
    cmd, total, inf = STK.build_stacked_cmd(FFMPEG, VER, a, b, dict({"top_pct": 30, "text_pct": 20}, **stack), media["dir"] / "txt.png",
                                            media["dir"] / (name + ".mp4"), Fraction(25), branding=branding, out_format="mp4")
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=codec_type,width,height,r_frame_rate,nb_read_packets,duration",
                                   "-of", "json", str(media["dir"] / (name + ".mp4"))], capture_output=True, text=True).stdout)
    return total, inf, {s["codec_type"]: s for s in j["streams"]}


def seg(path, n, fps="25/1", audio=True, w=640, h=360, a=0):
    return [{"src": path, "info": info(w, h, fps, audio), "in_frame": a, "n_frames": n}]


@needs_ffmpeg
@pytest.mark.parametrize("audio", ["a", "b", "mix"])
def test_shorter_clip_freezes_and_output_is_exactly_the_longer_length(media, audio):
    total, inf, st = run(media, "len_" + audio, seg(media["A"], 75), seg(media["B"], 125, w=360, h=640), {"audio": audio})
    v, a = st["video"], st["audio"]
    assert total == 125 and (v["width"], v["height"]) == (1080, 1920) and int(v["nb_read_packets"]) == 125
    assert abs(float(v["duration"]) - float(a["duration"])) < 1.5 / 25          # sound is cut/padded to the picture


@needs_ffmpeg
def test_inset_on_both_clips_runs_and_keeps_the_exact_size(media):
    total, _, st = run(media, "inset", seg(media["A"], 75), seg(media["B"], 125, w=360, h=640), {"audio": "a", "top_inset": 6, "bottom_inset": 3, "text_pct": 6})
    assert total == 125 and (st["video"]["width"], st["video"]["height"]) == (1080, 1920)


@needs_ffmpeg
def test_clip_a_longer_than_b_also_works_and_fill_mode_runs(media):
    total, _, st = run(media, "a_long", seg(media["A"], 75), seg(media["B"], 20, w=360, h=640), {"audio": "a", "top_fit": "fill", "top_x": 0.1, "bottom_fit": "fill", "bottom_y": 0.2})
    assert total == 75 and int(st["video"]["nb_read_packets"]) == 75


@needs_ffmpeg
def test_other_frame_rate_for_the_bottom_clip_is_converted_to_clip_a_rate(media):
    total, inf, st = run(media, "fps", seg(media["A"], 75), seg(media["B30"], 100, "30000/1001", False, 360, 640), {"audio": "a"})
    assert total == 83 and st["video"]["r_frame_rate"] == "25/1" and int(st["video"]["nb_read_packets"]) == 83


@needs_ffmpeg
def test_mix_with_only_one_soundtrack_uses_that_one(media):
    _, inf, st = run(media, "mix1", seg(media["A"], 75), seg(media["B30"], 100, "30000/1001", False, 360, 640), {"audio": "mix"})
    assert "audio" in st and inf["audio"] == "mix"


@needs_ffmpeg
def test_a_clip_without_sound_cannot_be_the_sound_source(media):
    with pytest.raises(STK.StackError):
        STK.build_stacked_cmd(FFMPEG, VER, seg(media["A"], 75), seg(media["B30"], 100, "30000/1001", False, 360, 640), {"audio": "b"},
                              media["dir"] / "txt.png", media["dir"] / "x.mp4", Fraction(25))


@needs_ffmpeg
def test_two_segments_in_clip_a_are_joined_before_layout(media):
    a = seg(media["A"], 30, a=5) + seg(media["A"], 20, a=40)
    total, _, st = run(media, "multi", a, seg(media["B"], 125, w=360, h=640), {"audio": "a"})
    assert total == 125 and int(st["video"]["nb_read_packets"]) == 125


@needs_ffmpeg
def test_logo_overlay_applies_to_the_whole_stacked_frame(media):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=200x100", "-frames:v", "1", str(media["dir"] / "logo.png")], check=True)
    br = {"out_w": 1080, "out_h": 1920, "fps": "25", "logo": {"path": str(media["dir"] / "logo.png"), "position": "top-right", "width_pct": 12, "margin_pct": 3, "opacity": 0.9}}
    total, _, st = run(media, "brand", seg(media["A"], 75), seg(media["B"], 125, w=360, h=640), {"audio": "a"}, br)
    assert total == 125 and (st["video"]["width"], st["video"]["height"]) == (1080, 1920)


# ---------------------------------------------------------------- side layout (16:9: clip(s) on the left, text pane on the right)
def test_side_geometry_rules():
    lw, tw, th, bh = STK.side_geometry(56, 50, True)
    assert lw % 2 == 0 and lw + tw == STK.OW and th + bh == STK.OH and th % 2 == 0
    assert STK.side_geometry(56, 50, False) == (lw, tw, STK.OH, 0)           # one clip uses the full height
    with pytest.raises(STK.StackError):
        STK.side_geometry(95, 50, True)                                      # text pane too narrow
    with pytest.raises(STK.StackError):
        STK.side_geometry(56, 5, True)                                       # a clip row too small


def run_side(media, name, a, b, stack, branding=None):
    cmd, total, inf = STK.build_stacked_cmd(FFMPEG, VER, a, b, dict({"layout": "side"}, **stack), media["dir"] / "pane.png",
                                            media["dir"] / (name + ".mp4"), Fraction(25), branding=branding, out_format="mp4")
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=codec_type,width,height,r_frame_rate,nb_read_packets,duration",
                                   "-of", "json", str(media["dir"] / (name + ".mp4"))], capture_output=True, text=True).stdout)
    return total, inf, {s["codec_type"]: s for s in j["streams"]}


@needs_ffmpeg
def test_side_layout_one_clip_is_1920x1080_with_the_text_pane(media):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xb30000:s=845x1080", "-frames:v", "1", str(media["dir"] / "pane.png")], check=True)
    total, inf, st = run_side(media, "side1", seg(media["A"], 75), [], {"audio": "a", "left_pct": 56})
    assert total == 75 and (st["video"]["width"], st["video"]["height"]) == (1920, 1080) and int(st["video"]["nb_read_packets"]) == 75
    assert inf["layout"] == "side" and inf["bottom_h"] == 0 and "audio" in st


@needs_ffmpeg
def test_side_layout_two_clips_top_bottom_longer_sets_length(media):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xb30000:s=845x1080", "-frames:v", "1", str(media["dir"] / "pane.png")], check=True)
    total, inf, st = run_side(media, "side2", seg(media["A"], 75), seg(media["B"], 125, w=360, h=640), {"audio": "mix", "split_pct": 60, "top_inset": 4})
    assert total == 125 and (st["video"]["width"], st["video"]["height"]) == (1920, 1080) and int(st["video"]["nb_read_packets"]) == 125
    assert inf["top_h"] + inf["bottom_h"] == 1080


@needs_ffmpeg
def test_side_layout_one_clip_cannot_take_sound_from_a_missing_clip(media):
    with pytest.raises(STK.StackError):
        STK.build_stacked_cmd(FFMPEG, VER, seg(media["A"], 75), [], {"layout": "side", "audio": "b"}, media["dir"] / "pane.png", media["dir"] / "x.mp4", Fraction(25))
    with pytest.raises(STK.StackError):                                  # the 9:16 layout still needs two clips
        STK.build_stacked_cmd(FFMPEG, VER, seg(media["A"], 75), [], {"layout": "vertical"}, media["dir"] / "pane.png", media["dir"] / "x.mp4", Fraction(25))


@needs_ffmpeg
def test_side_layout_takes_branding_at_1920x1080(media):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=200x100", "-frames:v", "1", str(media["dir"] / "logo.png")], check=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xb30000:s=845x1080", "-frames:v", "1", str(media["dir"] / "pane.png")], check=True)
    br = {"out_w": 1920, "out_h": 1080, "fps": "25", "logo": {"path": str(media["dir"] / "logo.png"), "position": "top-right", "width_pct": 10, "margin_pct": 2, "opacity": 1}}
    total, _, st = run_side(media, "side_brand", seg(media["A"], 75), seg(media["B"], 50, w=360, h=640), {"audio": "a"}, br)
    assert total == 75 and (st["video"]["width"], st["video"]["height"]) == (1920, 1080)


@needs_ffmpeg
def test_text_pane_can_be_on_the_left(media):
    from PIL import Image
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xb30000:s=845x1080", "-frames:v", "1", str(media["dir"] / "pane.png")], check=True)
    for pane, red_x, pic_x in (("left", 100, 1700), ("right", 1800, 200)):
        total, inf, st = run_side(media, "pane_" + pane, seg(media["A"], 50), seg(media["B"], 50, w=360, h=640), {"audio": "a", "pane": pane, "left_pct": 56})
        assert (st["video"]["width"], st["video"]["height"]) == (1920, 1080) and inf["pane"] == pane
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", "1", "-i", str(media["dir"] / ("pane_" + pane + ".mp4")), "-frames:v", "1", str(media["dir"] / ("pane_" + pane + ".png"))], check=True)
        im = Image.open(media["dir"] / ("pane_" + pane + ".png")).convert("RGB")
        r, g, b = im.getpixel((red_x, 540))
        assert r > 150 and g < 40 and b < 40                       # the red text pane is on the expected side
        r2, g2, b2 = im.getpixel((pic_x, 300))
        assert not (r2 > 150 and g2 < 40 and b2 < 40)              # and the clips are on the other side
