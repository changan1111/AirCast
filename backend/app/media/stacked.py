"""Stacked 9:16 export: clip A (top band), an explanation text row, clip B (bottom band). Command builder only (no execution).

Layout   1080x1920 = top band (clip A) + text row (a pre-rendered PNG) + bottom band (clip B). Heights are even and add up to 1920.
Length   the LONGER clip sets the length; the shorter one holds its last frame (tpad clone).
Fit      whole clip visible, centred, over a blurred copy of itself.   Fill   scaled to cover the band, cropped at (x, y) in 0..1.
Audio    A, B, or both mixed. The chosen source is padded with silence / trimmed to exactly the output length.
Both clips are cut with the same frame-exact method as a normal export (clipper.plan_segment); only the composition is new.
Pure logic: no database and no execution, so it is tested on its own.
"""
from fractions import Fraction

from . import clipper

W, H = 1080, 1920          # vertical stacked layout: top clip / text row / bottom clip
OW, OH = 1920, 1080        # side layout: clip(s) on the left, text pane on the right
MIN_CLIP_BAND = 160       # px: a picture row smaller than this is not useful
MIN_TEXT_BAND = 72        # px: a one-line headline strip
FIT, FILL = "fit", "fill"
AUDIO_MODES = ("a", "b", "mix")


class StackError(ValueError):
    pass


def band_heights(top_pct, text_pct):
    """(top, text, bottom) in pixels: all even, summing to H. Raises StackError if any band would be too small."""
    top = int(round(H * float(top_pct) / 100.0 / 2)) * 2
    txt = int(round(H * float(text_pct) / 100.0 / 2)) * 2
    bot = H - top - txt
    if min(top, bot) < MIN_CLIP_BAND or txt < MIN_TEXT_BAND:
        raise StackError("rows too small: the two clip rows need at least %d px and the text row %d px (top %d, text %d, bottom %d)"
                         % (MIN_CLIP_BAND, MIN_TEXT_BAND, top, txt, bot))
    return top, txt, bot


def side_geometry(left_pct, split_pct, has_b):
    """Side layout: (left_w, text_w, top_h, bottom_h). The left area holds one clip (full height) or two clips (top and bottom, split_pct % / rest)."""
    left_w = int(round(OW * float(left_pct) / 100.0 / 2)) * 2
    text_w = OW - left_w
    if left_w < 480 or text_w < 240:
        raise StackError("the clip area must be at least 480 px wide and the text pane at least 240 px (left %d, text %d)" % (left_w, text_w))
    if not has_b:
        return left_w, text_w, OH, 0
    top_h = int(round(OH * float(split_pct) / 100.0 / 2)) * 2
    bot_h = OH - top_h
    if min(top_h, bot_h) < MIN_CLIP_BAND:
        raise StackError("each clip row must be at least %d px tall (top %d, bottom %d)" % (MIN_CLIP_BAND, top_h, bot_h))
    return left_w, text_w, top_h, bot_h


def inset_px(band_h, pct, band_w=W):
    """Margin kept free around a Fit clip so the blurred copy shows on every side: pct % of the row height, even, never leaving < 64 px."""
    m = int(round(band_h * max(0.0, min(20.0, float(pct or 0))) / 100.0 / 2)) * 2
    return max(0, min(m, (min(band_w, band_h) - 64) // 2 // 2 * 2))


def frames_at(n, fps_src, fps_out):
    """How many output frames a clip of n source frames lasts when shown at the output rate."""
    return max(1, int(round(Fraction(n) * Fraction(fps_out) / Fraction(fps_src))))


def total_frames(n_a, fps_a, n_b, fps_b):
    """Output length in frames at clip A's rate: the longer clip wins. Returns (total, b_frames_at_out_rate)."""
    nb_out = frames_at(n_b, fps_b, fps_a)
    return max(int(n_a), nb_out), nb_out


def display_size(info):
    v = info["video"]
    w, h = int(v["width"]), int(v["height"])
    sar = Fraction(v.get("sar") or "1")
    if sar != 1:
        w = int(w * sar.numerator / sar.denominator) // 2 * 2
    return w, h


def _fit_filters(src, tag, bw, bh, inset=0):
    """Whole picture centred in bw x bh (minus an inset on every side) over a heavily blurred, enlarged copy of itself."""
    sw, sh = max(16, bw // 8 // 2 * 2), max(16, bh // 8 // 2 * 2)
    return [
        "%ssplit=2[%sf][%sg]" % (src, tag, tag),
        "[%sg]scale=%d:%d:force_original_aspect_ratio=increase:flags=bilinear,crop=%d:%d,boxblur=luma_radius=3:luma_power=2:chroma_radius=3,"
        "scale=%d:%d:flags=bicubic,eq=brightness=-0.08,setsar=1[%sbg]" % (tag, sw, sh, sw, sh, bw, bh, tag),
        "[%sf]scale=%d:%d:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,setsar=1[%sfg]" % (tag, bw - 2 * inset, bh - 2 * inset, tag),
        "[%sbg][%sfg]overlay=x='(main_w-overlay_w)/2':y='(main_h-overlay_h)/2':format=auto,format=yuv420p,setsar=1[%s]" % (tag, tag, tag),
    ]


def _plain_fit_filters(src, tag, bw, bh):
    """Whole picture centred in bw x bh on plain black (no blurred copy, no margin). Used by the news (side) layouts."""
    return ["%sscale=%d:%d:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,setsar=1,"
            "pad=%d:%d:'trunc((ow-iw)/4)*2':'trunc((oh-ih)/4)*2':black,format=yuv420p,setsar=1[%s]" % (src, bw, bh, bw, bh, tag)]


def _fill_filters(src, tag, bw, bh, cx, cy):
    return ["%sscale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=%d:%d:x='trunc(%.4f*(iw-%d)/2)*2':y='trunc(%.4f*(ih-%d)/2)*2',format=yuv420p,setsar=1[%s]"
            % (src, bw, bh, bw, bh, cx, bw, cy, bh, tag)]


def band_filters(src, tag, bw, bh, fit, cx=0.5, cy=0.5, inset=0, plain=False):
    """Filter strings turning the stream labelled src into a bw x bh stream labelled [tag].
    plain: Fit shows the whole picture on black instead of over a blurred copy (the news / side layouts)."""
    if fit == FILL:
        return _fill_filters(src, tag, bw, bh, min(1.0, max(0.0, cx)), min(1.0, max(0.0, cy)))
    if fit == FIT:
        if plain:
            return _plain_fit_filters(src, tag, bw, bh)
        return _fit_filters(src, tag, bw, bh, int(inset))
    raise StackError("fit must be 'fit' or 'fill'")


def _setpts_by_count(fps):
    fps = Fraction(fps)
    return "setpts=%d*N/(%d*TB)" % (fps.denominator, fps.numerator)


def _clip(cmd, graph, segs, base, tag, fps_out, total, audio_mode, sr, seek_mode, want_audio):
    """Cut + join one clip's segments, bring it to the output rate, hold its last frame, cut at `total` frames.
    Appends -i inputs to cmd and filters to graph. Returns (video_label, audio_label_or_None, n_inputs)."""
    fps_clip = clipper.fps_of(segs[0]["info"])
    dims0 = display_size(segs[0]["info"])
    vl, al, has_a = [], [], True
    for k, seg in enumerate(segs):
        idx = base + k
        pl = clipper.plan_segment(idx, seg, "source", audio_mode, sr, 0.5, str(fps_clip) if k else None, seek_mode)
        if seek_mode == "input":
            cmd += ["-ss", clipper._sec(pl["target"]), "-i", seg["src"]]
        else:
            cmd += ["-i", seg["src"]]
        v = pl["v"]
        if display_size(seg["info"]) != dims0:       # concat needs equal sizes; recordings of one series normally are
            lbl = "[v%d]" % idx
            v = v[:-len(lbl)] + ",scale=%d:%d:flags=bicubic,setsar=1%s" % (dims0[0], dims0[1], lbl)
        graph.append(v)
        vl.append("[v%d]" % idx)
        if not want_audio:
            has_a = False
        elif pl["a"]:
            graph.append(pl["a"])
            al.append("[a%d]" % idx)
        else:
            has_a = False
    n = len(segs)
    if n == 1:
        jv, ja = vl[0], (al[0] if has_a else None)
    else:
        pairs = "".join("%s%s" % (vl[i], al[i] if has_a else "") for i in range(n))
        graph.append("%sconcat=n=%d:v=1:a=%d[%sjv]%s" % (pairs, n, 1 if has_a else 0, tag, ("[%sja]" % tag) if has_a else ""))
        jv, ja = "[%sjv]" % tag, ("[%sja]" % tag) if has_a else None
    chain = []
    if Fraction(fps_clip) != Fraction(fps_out):
        chain.append("fps=%s" % Fraction(fps_out))
    chain += ["tpad=stop_mode=clone:stop=-1", "trim=end_frame=%d" % total, _setpts_by_count(fps_out), "setsar=1"]
    graph.append("%s%s[%sv]" % (jv, ",".join(chain), tag))
    return "[%sv]" % tag, ja, n


def build_stacked_cmd(ffmpeg, ffver, segs_a, segs_b, stack, text_png, out, fps_out, seek_mode="input", audio_mode="auto", sr=48000,
                      crf=18, x264_preset="veryfast", out_format=None, branding=None):
    """segs_a / segs_b: [{'src','info','in_frame','n_frames'}] as for a normal export (A = top / only clip, B = bottom clip; segs_b may be empty
    in the side layout). stack: {layout 'vertical'|'side', top_pct, text_pct (vertical) | left_pct, split_pct (side), top_fit, top_x, top_y, top_inset,
    bottom_fit, bottom_x, bottom_y, bottom_inset, audio, mix_b_gain}. text_png: the pre-rendered text row (vertical: 1080 x row height) or
    pane (side: pane width x 1080). branding: as clipper.build_export_cmd, sized to the output.
    Returns (cmd, total_frames, info) where info has the geometry and the clip lengths at the output rate."""
    if not segs_a:
        raise StackError("the main clip needs at least one segment")
    layout = stack.get("layout", "vertical")
    if layout not in ("vertical", "side"):
        raise StackError("layout must be 'vertical' or 'side'")
    has_b = bool(segs_b)
    if layout == "vertical" and not has_b:
        raise StackError("the stacked layout needs two clips")
    audio = stack.get("audio", "a")
    if audio not in AUDIO_MODES:
        raise StackError("audio must be one of %s" % ", ".join(AUDIO_MODES))
    if not has_b and audio != "a":
        raise StackError("with one clip the sound can only come from it")
    fps_out = Fraction(fps_out)
    if layout == "vertical":
        top_h, txt_h, bot_h = band_heights(stack.get("top_pct", 34), stack.get("text_pct", 12))
        out_w, out_h, clip_w, text_w, text_h = W, H, W, W, txt_h
    else:
        clip_w, text_w, top_h, bot_h = side_geometry(stack.get("left_pct", 56), stack.get("split_pct", 50), has_b)
        out_w, out_h, text_h = OW, OH, OH
    n_a = sum(int(s["n_frames"]) for s in segs_a)
    if Fraction(clipper.fps_of(segs_a[0]["info"])) != fps_out:
        raise StackError("internal error: output rate must be clip A's rate")
    if has_b:
        n_b = sum(int(s["n_frames"]) for s in segs_b)
        total, nb_out = total_frames(n_a, clipper.fps_of(segs_a[0]["info"]), n_b, clipper.fps_of(segs_b[0]["info"]))
    else:
        total, nb_out = n_a, 0

    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y"]
    graph = []
    # audio chains are only built for the clip(s) whose sound is used (an unconnected filter output is an ffmpeg error)
    va, aa, na = _clip(cmd, graph, segs_a, 0, "a", fps_out, total, audio_mode, sr, seek_mode, audio in ("a", "mix"))
    vb, ab, nb = (_clip(cmd, graph, segs_b, na, "b", fps_out, total, audio_mode, sr, seek_mode, audio in ("b", "mix")) if has_b else (None, None, 0))
    nxt = na + nb
    graph += band_filters(va, "ta", clip_w, top_h, stack.get("top_fit", FIT), stack.get("top_x", 0.5), stack.get("top_y", 0.5),
                          inset_px(top_h, stack.get("top_inset", 0), clip_w), plain=(layout == "side"))
    if has_b:
        graph += band_filters(vb, "bb", clip_w, bot_h, stack.get("bottom_fit", FIT), stack.get("bottom_x", 0.5), stack.get("bottom_y", 0.5),
                              inset_px(bot_h, stack.get("bottom_inset", 0), clip_w), plain=(layout == "side"))
    cmd += ["-loop", "1", "-framerate", str(fps_out), "-i", str(text_png)]
    graph.append("[%d:v]scale=%d:%d,format=yuv420p,trim=end_frame=%d,%s,setsar=1[tx]" % (nxt, text_w, text_h, total, _setpts_by_count(fps_out)))   # exact size even if the PNG is off
    nxt += 1
    if layout == "vertical":
        graph.append("[ta][tx][bb]vstack=inputs=3,format=yuv420p,setsar=1[vst]")
    else:
        left = "[ta]"
        if has_b:
            graph.append("[ta][bb]vstack=inputs=2[lc]")
            left = "[lc]"
        order = "[tx]%s" % left if stack.get("pane") == "left" else "%s[tx]" % left          # text pane on the left or on the right
        graph.append("%shstack=inputs=2,format=yuv420p,setsar=1[vst]" % order)
    vlab = "[vst]"

    # ---- audio: the chosen source(s), padded with silence / cut to exactly the output length
    n_samples = int(round(Fraction(total) * sr / fps_out))
    fit_audio = lambda src, tag, extra="": "%s%sapad,atrim=end_sample=%d,asetpts=PTS-STARTPTS[%s]" % (src, extra, n_samples, tag)
    alab, has_audio = None, False
    if audio == "a" and aa:
        graph.append(fit_audio(aa, "fa"))
        alab, has_audio = "[fa]", True
    elif audio == "b" and ab:
        graph.append(fit_audio(ab, "fa"))
        alab, has_audio = "[fa]", True
    elif audio == "mix" and (aa or ab):
        if aa and ab:
            g = min(2.0, max(0.0, float(stack.get("mix_b_gain", 0.7))))
            if tuple(ffver) >= (4, 4):
                mixer = "amix=inputs=2:normalize=0:duration=first"
            else:
                mixer = "amix=inputs=2:duration=first,volume=2"
            graph.append(fit_audio(aa, "xa"))
            graph.append(fit_audio(ab, "xb", "volume=%.3f," % g))
            graph.append("[xa][xb]%s,alimiter=limit=0.97[fa]" % mixer)
        else:
            graph.append(fit_audio(aa or ab, "fa"))
        alab, has_audio = "[fa]", True
    elif audio != "mix" and not (aa if audio == "a" else ab):
        raise StackError("the clip chosen for the sound has no audio track")

    if branding:
        vlab, alab, total_out = clipper.apply_branding(cmd, graph, vlab, alab or "", has_audio, nxt, branding, sr, total)
    else:
        total_out = total
    cmd += ["-filter_complex", ";".join(graph), "-map", vlab]
    if has_audio:
        cmd += ["-map", alab]
    cmd += ["-frames:v", str(total_out)] + clipper.fps_mode_args(ffver)
    cmd += clipper.encode_args("h264", has_audio, sr, crf, x264_preset)
    if out_format:
        cmd += ["-f", out_format]
    cmd += [str(out)]
    return cmd, total_out, {"layout": layout, "pane": (stack.get("pane", "right") if layout == "side" else None), "out_w": out_w, "out_h": out_h, "top_h": top_h, "bottom_h": bot_h, "text_w": text_w, "text_h": text_h,
                            "main_frames": total, "a_frames": n_a, "b_frames_at_out_rate": nb_out, "audio": ("none" if not has_audio else audio)}
