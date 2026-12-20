"""FFmpeg command builders (no execution here). Frame-exact method validated by the Phase 0 toolkit.

Rules: integer source frames; rational fps; seek on input a few frames BEFORE the In frame, trim by
frame count in the graph; bwdif (send_frame) only for interlaced sources, before trim/scale/crop;
audio trimmed by sample count; NAS originals are only ever read.
"""
from fractions import Fraction

PRE_ROLL = 4
SEEK_EPS = Fraction(1, 1000)
# setfield=prog marks frames progressive after bwdif so later scaling/encoding is not field-aware
DEINT = "bwdif=mode=send_frame:parity=auto:deint=all,setfield=mode=prog"


def _sec(x):
    return "%.6f" % float(x)


def fps_of(info):
    return Fraction(info["video"]["fps"])


def needs_deint(info, override=None):
    if override is not None:
        return bool(override)
    return bool(info.get("interlaced"))


def vertical_crop_expr(pos, ratio="9/16"):
    cw = "trunc(ih*%s/2)*2" % ratio
    return "crop=w='%s':h=ih:x='trunc(%.4f*(iw-%s)/2)*2':y=0" % (cw, float(pos), cw)


def video_chain(idx, info, n, pre_eff, preset, deint, crop_pos, force_fps=None, renumber=None):
    f = []
    if deint:
        f.append(DEINT)
    f.append("trim=start_frame=%d:end_frame=%d" % (pre_eff, pre_eff + n))
    if renumber:        # the source's timestamps are not trustworthy (joined live-capture parts): space the frames by their COUNT
        f.append("setpts=%d*N/(%d*TB)" % (renumber.denominator, renumber.numerator))
    else:
        f.append("setpts=PTS-STARTPTS")
    f.append("format=yuv420p")
    if force_fps:
        f.append("fps=%s" % force_fps)
    if preset != "native":
        sar = Fraction(info["video"].get("sar") or "1")
        w, h = int(info["video"]["width"]), int(info["video"]["height"])
        if sar != 1:
            f.append("scale=trunc(iw*%d/%d/2)*2:ih,setsar=1" % (sar.numerator, sar.denominator))
            w = int(w * sar.numerator / sar.denominator) // 2 * 2
        if preset == "landscape":
            if (w, h) != (1920, 1080):
                f.append("scale=1920:1080:flags=lanczos:force_original_aspect_ratio=decrease")
                f.append("pad=1920:1080:(ow-iw)/2:(oh-ih)/2")
            f.append("setsar=1")
        elif preset == "vertical":
            f.append(vertical_crop_expr(crop_pos))
            f.append("scale=1080:1920:flags=lanczos")
            f.append("setsar=1")
        elif preset == "square":
            f.append(vertical_crop_expr(crop_pos, "1"))
            f.append("scale=1080:1080:flags=lanczos")
            f.append("setsar=1")
        elif preset != "source":
            raise ValueError("unknown preset %s" % preset)
    f.append("format=yuv420p")
    return "[%d:v:0]%s[v%d]" % (idx, ",".join(f), idx)


def audio_source(idx, info, mode="auto"):
    aud = info.get("audio") or []
    if not aud:
        return None
    if mode == "auto":
        if len(aud) >= 2 and all((a.get("channels") or 0) == 1 for a in aud[:2]):
            mode = "join:0,1"
        else:
            mode = "stream:0"
    if mode.startswith("join:"):
        i, j = [int(x) for x in mode[5:].split(",")]
        return "[%d:a:%d][%d:a:%d]join=inputs=2:channel_layout=stereo:map=0.0-FL|1.0-FR" % (idx, i, idx, j)
    i = int(mode.split(":")[1]) if mode.startswith("stream:") else 0
    ch = aud[i].get("channels") or 2
    pre = "[%d:a:%d]" % (idx, i)
    if ch == 1:
        return pre + "pan=stereo|c0=c0|c1=c0"
    if ch > 2:
        return pre + "pan=stereo|c0=c0|c1=c1"
    return pre + "anull"


def audio_chain(idx, info, mode, sr, pre_s, s):
    src = audio_source(idx, info, mode)
    if not src:
        return None
    return "%s,aresample=%d,atrim=start_sample=%d:end_sample=%d,asetpts=PTS-STARTPTS[a%d]" % (
        src, sr, pre_s, pre_s + s, idx)


def plan_segment(idx, seg, preset, audio_mode, sr, crop_pos, force_fps=None, seek_mode="input"):
    info, a, n = seg["info"], int(seg["in_frame"]), int(seg["n_frames"])
    fps = fps_of(info)
    if seek_mode == "decode":
        pre_eff, target = a, None
        pre_s = int(round(Fraction(a) * sr / fps))
    else:
        pre_eff = min(PRE_ROLL, a)
        base = Fraction(a - pre_eff) / fps
        target = base - SEEK_EPS
        if target < 0:
            target = Fraction(0)
        pre_s = int(round((Fraction(pre_eff) / fps + (base - target)) * sr))
    s = int(round(Fraction(n) * sr / fps))
    deint = needs_deint(info, seg.get("deinterlace"))
    return {"target": target, "deint": deint,
            "v": video_chain(idx, info, n, pre_eff, preset, deint, crop_pos, force_fps, fps if seg.get("renumber") else None),
            "a": audio_chain(idx, info, audio_mode, sr, pre_s, s)}


def encode_args(encode, has_audio, sr, crf=18, x264_preset="veryfast"):
    if encode == "png_frame":
        return ["-c:v", "png", "-f", "image2", "-update", "1"]
    if encode == "lossless_test":
        a = ["-c:v", "libx264", "-qp", "0", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
        if has_audio:
            a += ["-c:a", "pcm_s16le"]
        return a
    a = ["-c:v", "libx264", "-preset", x264_preset, "-crf", str(crf), "-profile:v", "high", "-level:v", "4.2",
         "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    if has_audio:
        a += ["-c:a", "aac", "-b:a", "192k", "-ar", str(sr), "-ac", "2"]
    a += ["-movflags", "+faststart", "-write_tmcd", "0"]
    return a


def media_clip_filters(w, h, fps):
    """Normalise an intro/outro asset to the output raster/rate (no labels)."""
    return ("fps=%s,scale=%d:%d:force_original_aspect_ratio=decrease:flags=lanczos,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,"
            "setsar=1,format=yuv420p" % (fps, w, h, w, h))


def media_clip_chain(idx, w, h, fps, frames=None):
    f = media_clip_filters(w, h, fps)
    if frames:
        f += ",trim=end_frame=%d,setpts=PTS-STARTPTS" % frames
    return "[%d:v:0]%s[iv%d]" % (idx, f, idx)


def media_clip_audio(idx, has_audio, frames, fps, sr, tag):
    """Stereo 48k audio exactly as long as its video (padded with silence / trimmed by samples)."""
    n = int(round(Fraction(frames) * sr / Fraction(fps)))
    if has_audio:
        src = "[%d:a:0]aresample=%d,aformat=sample_fmts=fltp:channel_layouts=stereo,apad" % (idx, sr)
    else:
        src = "anullsrc=r=%d:cl=stereo,aformat=sample_fmts=fltp" % sr
    return "%s,atrim=end_sample=%d,asetpts=PTS-STARTPTS[%s]" % (src, n, tag)


def overlay_xy(position, margin_px):
    return {"top-left": ("%d" % margin_px, "%d" % margin_px),
            "top-right": ("main_w-overlay_w-%d" % margin_px, "%d" % margin_px),
            "bottom-left": ("%d" % margin_px, "main_h-overlay_h-%d" % margin_px),
            "bottom-right": ("main_w-overlay_w-%d" % margin_px, "main_h-overlay_h-%d" % margin_px)}[position]


def fps_mode_args(ffmpeg_version_major_minor):
    return ["-fps_mode", "passthrough"] if ffmpeg_version_major_minor >= (5, 1) else ["-vsync", "0"]


def apply_branding(cmd, graph, vlab, alab, has_audio, nxt, branding, sr, total):
    """Logo, lower-third and intro/outro around an already-built clip. Appends inputs to cmd and filters to graph;
    nxt = number of -i inputs already on the command. Returns (vlab, alab, total_frames). Shared by the normal and stacked exports."""
    out_w, out_h, bfps = branding["out_w"], branding["out_h"], branding["fps"]
    lg, lt = branding.get("logo"), branding.get("lower_third")
    if lg:
        cmd += ["-loop", "1", "-framerate", "25", "-i", lg["path"]]
        lw = max(8, int(out_w * lg["width_pct"] / 100.0) // 2 * 2)
        lx, ly = overlay_xy(lg["position"], int(out_w * lg["margin_pct"] / 100.0))
        graph.append("[%d:v]scale=%d:-1,format=rgba,colorchannelmixer=aa=%.3f[logo]" % (nxt, lw, lg["opacity"]))
        graph.append("%s[logo]overlay=x=%s:y=%s:format=auto:shortest=1[vlogo]" % (vlab, lx, ly))   # looped image is infinite: end with the clip
        vlab = "[vlogo]"
        nxt += 1
    if lt:
        cmd += ["-loop", "1", "-framerate", "25", "-t", "%.3f" % lt["duration_s"], "-i", lt["png"]]
        if lt.get("static"):
            graph.append("[%d:v]format=rgba[lt]" % nxt)
        else:
            d = float(lt["duration_s"])
            graph.append("[%d:v]format=rgba,fade=t=in:st=0:d=0.3:alpha=1,fade=t=out:st=%.3f:d=0.3:alpha=1,setpts=PTS+%.3f/TB[lt]"
                         % (nxt, max(0.0, d - 0.3), float(lt["start_s"])))
        graph.append("%s[lt]overlay=x=%d:y=%d:eof_action=pass:format=auto[vbrand]" % (vlab, lt["x"], lt["y"]))
        vlab = "[vbrand]"
        nxt += 1
    parts_v, parts_a = [], []
    for kind in ("intro", "outro"):
        b = branding.get(kind)
        if not b:
            continue
        cmd += ["-i", b["path"]]
        graph.append(media_clip_chain(nxt, out_w, out_h, bfps, b["frames"]))
        if has_audio:
            graph.append(media_clip_audio(nxt, b["has_audio"], b["frames"], bfps, sr, "ia%d" % nxt))
        (parts_v if kind == "intro" else parts_v).append((kind, nxt))
        nxt += 1
    if parts_v:
        order = [x for x in parts_v if x[0] == "intro"] + [("main", None)] + [x for x in parts_v if x[0] == "outro"]
        segs_in = ""
        for kind, i in order:
            if kind == "main":
                segs_in += "%s%s" % (vlab, alab if has_audio else "")
            else:
                segs_in += "[iv%d]%s" % (i, ("[ia%d]" % i) if has_audio else "")
        graph.append("%sconcat=n=%d:v=1:a=%d[vfinal]%s" % (segs_in, len(order), 1 if has_audio else 0, "[afinal]" if has_audio else ""))
        vlab, alab = "[vfinal]", "[afinal]"
        total += sum(branding[k]["frames"] for k in ("intro", "outro") if branding.get(k))
    return vlab, alab, total


def build_export_cmd(ffmpeg, ffver, segments, out, preset="landscape", encode="h264", crop_pos=0.5,
                     seek_mode="input", audio_mode="auto", sr=48000, crf=18, x264_preset="veryfast",
                     force_fps=None, out_format=None, branding=None):
    """segments: [{'src','info','in_frame','n_frames','deinterlace'?}] -> (cmd, total_frames, plans).

    branding (optional, Phase 2): {'out_w','out_h','fps', 'logo': {path,position,width_pct,margin_pct,opacity},
      'lower_third': {png,x,y,start_s,duration_s,static}, 'intro': {path,frames,has_audio}, 'outro': {...}}
    Overlays touch only the clip portion; intro/outro are normalised and concatenated around it."""
    if seek_mode not in ("input", "decode"):
        raise ValueError("seek_mode must be input or decode")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y"]
    plans, vparts, aparts = [], [], []
    for i, seg in enumerate(segments):
        pl = plan_segment(i, seg, preset, audio_mode, sr, crop_pos, force_fps if i else None, seek_mode)
        plans.append(pl)
        if seek_mode == "input":
            cmd += ["-ss", _sec(pl["target"]), "-i", seg["src"]]
        else:
            cmd += ["-i", seg["src"]]
        vparts.append(pl["v"])
        if pl["a"] and encode != "png_frame":
            aparts.append(pl["a"])
    has_audio = len(aparts) == len(segments)
    graph = list(vparts) + (aparts if has_audio else [])
    n = len(segments)
    if n == 1:
        vlab, alab = "[v0]", "[a0]"
    else:
        pairs = "".join("[v%d]%s" % (i, ("[a%d]" % i) if has_audio else "") for i in range(n))
        graph.append("%sconcat=n=%d:v=1:a=%d[vout]%s" % (pairs, n, 1 if has_audio else 0, "[aout]" if has_audio else ""))
        vlab, alab = "[vout]", "[aout]"
    total = sum(int(s["n_frames"]) for s in segments)
    if encode == "png_frame":
        has_audio = False
    if branding:
        vlab, alab, total = apply_branding(cmd, graph, vlab, alab, has_audio, len(segments), branding, sr, total)
    cmd += ["-filter_complex", ";".join(graph), "-map", vlab]
    if has_audio:
        cmd += ["-map", alab]
    cmd += ["-frames:v", str(total)] + fps_mode_args(ffver)
    cmd += encode_args(encode, has_audio, sr, crf, x264_preset)
    if out_format:
        cmd += ["-f", out_format]
    cmd += [str(out)]
    return cmd, total, plans


PROXY_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium")


def build_proxy_cmd(ffmpeg, ffver, src, out, info, height=540, crf=26, audio_mode="auto", sr=48000, deint=None, preset="veryfast", audio_kbps=128, audio_ch=2, lowres=0, start_frame=0, n_frames=None):
    """Browser proxy: same fps, same frame count, 1 s GOP, faststart, progressive."""
    fps = fps_of(info)
    gop = max(1, int(round(float(fps))))
    vf = []
    if needs_deint(info, deint):
        vf.append(DEINT)
    sar = Fraction(info["video"].get("sar") or "1")
    if sar != 1:
        vf.append("scale=trunc(iw*%d/%d/2)*2:ih,setsar=1" % (sar.numerator, sar.denominator))
    vf += ["format=yuv420p", "scale=-2:%d:flags=bicubic" % height, "format=yuv420p"]
    graph = "[0:v:0]%s[v]" % ",".join(vf)
    asrc = audio_source(0, info, audio_mode)
    if asrc:
        graph += ";%s,aresample=%d[a]" % (asrc, sr)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y"]
    # Half-size decode: only for MPEG-2 (XDCAM) sources, where it is a safe speed-up. Preview only; exports never use it.
    if int(lowres or 0) == 1 and (info["video"].get("codec") or "").lower() == "mpeg2video":
        cmd += ["-lowres", "1"]
    if start_frame or n_frames:       # chunk preview: read only this part of the recording (frame numbers are the recording's own, counted from its first frame)
        fps_f = Fraction(info["video"]["fps"]) if info["video"].get("fps") else None
        if fps_f is None:
            raise ValueError("frame rate unknown; cannot build a chunk preview")
        if start_frame:
            cmd += ["-ss", "%.6f" % float(Fraction(int(start_frame)) / fps_f)]
        if n_frames:
            cmd += ["-t", "%.6f" % float(Fraction(int(n_frames)) / fps_f)]
    cmd += ["-i", str(src), "-filter_complex", graph, "-map", "[v]"]
    if asrc:
        cmd += ["-map", "[a]"]
    cmd += fps_mode_args(ffver)
    cmd += ["-c:v", "libx264", "-preset", preset if preset in PROXY_PRESETS else "veryfast", "-crf", str(crf), "-profile:v", "high", "-level:v", "4.0",
            "-pix_fmt", "yuv420p", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-bf", "2"]
    if asrc:
        cmd += ["-c:a", "aac", "-b:a", "%dk" % max(24, min(int(audio_kbps), 192)), "-ar", str(sr), "-ac", "1" if int(audio_ch) == 1 else "2"]
    cmd += ["-movflags", "+faststart", "-write_tmcd", "0", "-f", "mp4", str(out)]
    return cmd
