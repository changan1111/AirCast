"""Job worker: N threads claim jobs from PostgreSQL. One worker process per host/container.

Crash safety: ffmpeg writes to tmp/*.part and the file is renamed atomically only after validation;
running jobs carry a heartbeat; a restarted worker immediately recovers its host's orphaned jobs and any
job with a stale heartbeat is requeued by the maintenance thread.
"""
import json
import logging
import os
import re
import shutil
import socket
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

from . import db, VERSION
from . import services_jobs as jobs
from .config import get_settings
from . import branding as branding_mod
from . import thumbs
from . import activity_log as AL
from . import services_metrics as MX
from .media import clipper, edges, parproxy as PP, probe as P, promote as PR
from .media import stacked as stacked_mod
from .media.ffrun import FFResult, ffmpeg_version_major_minor, run_ffmpeg
from .services_storage import disk_ok, free_gb, nas_is_writable

log = logging.getLogger("aircast.worker")
HOST = socket.gethostname()
WORKER_ID = "%s-%d" % (HOST, os.getpid())
NAS_ERR = re.compile(r"input/output error|stale file|no such file|connection (reset|refused|timed out)|"
                     r"transport endpoint|host is down|network is unreachable|timed out|i/o error", re.I)


class Retryable(Exception):
    pass


class Fatal(Exception):
    pass


class Cancelled(Exception):
    pass


def rec_info(r):
    return {"video": {"fps": "%d/%d" % (r["fps_num"], r["fps_den"]), "width": r["width"], "height": r["height"],
                      "sar": r["sar"] or "1", "codec": r.get("codec")},
            "audio": r["audio"] or [], "interlaced": bool(r["interlaced"])}


def _source_path(rel):
    s = get_settings()
    root = Path(s.nas_root).resolve()
    p = (root / rel).resolve()
    if root not in p.parents:
        raise Fatal("path escapes NAS root")
    return p


def _fsize(path):
    """Size of a finished preview file, for the Metrics tab (None if it cannot be read)."""
    try:
        return os.path.getsize(str(path))
    except OSError:
        return None


def _hb(job_id):
    def cb(progress):
        with db.conn() as c:
            jobs.heartbeat(c, job_id, progress)
        AL.progress(job_id, progress)
    return cb


def _cancel_check(job_id):
    def chk():
        with db.conn() as c:
            return jobs.is_cancel_requested(c, job_id)
    return chk


def _classify(res):
    if NAS_ERR.search(res.err_tail or ""):
        raise Retryable("NAS read problem: %s" % (res.err_tail.strip().splitlines() or [""])[-1][:200])
    raise Fatal("ffmpeg failed (rc=%s): %s" % (res.rc, (res.err_tail.strip().splitlines() or [""])[-1][:300]))


# ------------------------------------------------------------------ proxy
def _drop_chunks(c, rid, only_inside=None, keep_id=None):
    """Delete chunk previews of a recording (rows and files). only_inside=(start, end): just those lying fully inside that range."""
    q, args = "SELECT id, path, start_frame, n_frames FROM recording_chunks WHERE recording_id=%s", [rid]
    if keep_id is not None:
        q += " AND id<>%s"
        args.append(keep_id)
    for r in c.execute(q, args).fetchall():
        if only_inside and not (r["start_frame"] >= only_inside[0] and r["start_frame"] + r["n_frames"] <= only_inside[1]):
            continue
        _rm(r["path"] or "")
        c.execute("DELETE FROM recording_chunks WHERE id=%s", (r["id"],))


def handle_proxy(job):
    if job["payload"].get("chunk_id"):
        return handle_chunk(job)
    s = get_settings()
    rid = job["payload"]["recording_id"]
    with db.conn() as c:
        rec = c.execute("SELECT * FROM recordings WHERE id=%s", (rid,)).fetchone()
        if not rec or rec["state"] != "COMPLETE":
            return {"skipped": "recording not complete"}
        if rec["proxy_status"] == "ready" and rec["proxy_path"] and os.path.exists(rec["proxy_path"]):
            return {"skipped": "proxy already ready"}
        c.execute("UPDATE recordings SET proxy_status='processing', proxy_error=NULL WHERE id=%s", (rid,))
    gen = rec["generation"]
    if not disk_ok(2.0):
        raise Retryable("insufficient free disk space (< %.0f GB free)" % s.min_free_gb)
    src = _source_path(rec["rel_path"])
    if not src.exists():
        raise Retryable("source file not reachable on the NAS")
    s.ensure_dirs()
    tmp = s.tmp_dir / ("proxy_%d_%d.mp4.part" % (rid, gen))
    final = s.proxies_dir / ("%d_%d.mp4" % (rid, gen))
    cmd = clipper.build_proxy_cmd(s.ffmpeg, ffmpeg_version_major_minor(s.ffmpeg), str(src), tmp, rec_info(rec),
                                  s.proxy_height, s.proxy_crf, s.audio_mode, preset=s.proxy_preset,
                                  audio_kbps=s.proxy_audio_kbps, audio_ch=s.proxy_audio_channels, lowres=s.proxy_lowres)
    res, via_capture, parallel_used = None, False, False
    if s.live_promote_proxy:
        # a recording that was captured while it was written already has its preview: join the parts (seconds) instead of decoding the original again
        t_p = time.time()
        try:
            n_p = PR.promote(s.ffmpeg, s.ffprobe, s.live_dir / str(rid), rec, Fraction(rec["fps_num"], rec["fps_den"]), tmp, s.tmp_dir, "%d_%d" % (rid, gen), s.proxy_audio_kbps)
            res, via_capture = FFResult(0, "", n_p, False, time.time() - t_p), True
        except PR.Skip as e:
            log.info("recording %s: the live capture is not used as the preview (%s); building from the original", rid, e)
        except Exception:
            log.exception("recording %s: joining the live capture failed; building from the original", rid)
            _rm(tmp)
    fpsf = (rec["fps_num"] / rec["fps_den"]) if rec["fps_num"] and rec["fps_den"] else 0
    if res is None and PP.worth_it(rec["n_frames"], fpsf, s.proxy_parallel_workers):
        # several FFmpeg processes, each making one part of the recording (see media/parproxy.py); any doubt about the result -> None -> single build below
        try:
            res = PP.build(s.ffmpeg, s.ffprobe, ffmpeg_version_major_minor(s.ffmpeg), str(src), tmp, rec_info(rec), rec["n_frames"], str(s.tmp_dir),
                           "%d_%d" % (rid, gen), s.proxy_parallel_workers, s.proxy_height, s.proxy_crf, s.proxy_preset, s.audio_mode,
                           audio_kbps=s.proxy_audio_kbps, audio_ch=s.proxy_audio_channels, lowres=s.proxy_lowres,
                           on_progress=_hb(job["id"]), should_cancel=_cancel_check(job["id"]), log=log.warning, nice=s.background_nice)
        except Exception:
            log.exception("parallel proxy failed for recording %s; using the single-process build", rid)
            res = None
        parallel_used = res is not None
    if res is None:
        res = run_ffmpeg(cmd, rec["n_frames"], _hb(job["id"]), _cancel_check(job["id"]), nice=s.background_nice)    # lower priority than preview windows
    if res.cancelled:
        _rm(tmp)
        raise Cancelled()
    if res.rc != 0:
        _rm(tmp)
        _classify(res)
    expected = rec["n_frames"]
    with db.conn() as c:
        cur = c.execute("SELECT generation FROM recordings WHERE id=%s", (rid,)).fetchone()
        if not cur or cur["generation"] != gen:
            _rm(tmp)
            return {"skipped": "source changed while the proxy was being made"}
        os.replace(str(tmp), str(final))
        c.execute("UPDATE recordings SET proxy_status='ready', proxy_path=%s, proxy_error=NULL, n_frames=%s, "
                  "n_frames_source='decoded', updated_at=now() WHERE id=%s", (str(final), res.frames, rid))
        _drop_chunks(c, rid)                     # the full preview replaces any chunk previews
        if expected and res.frames != expected:
            c.execute("INSERT INTO recording_events(recording_id, kind, detail) VALUES (%s,'FRAME_COUNT_CORRECTED',%s)",
                      (rid, "container said %d frames, full decode produced %d" % (expected, res.frames)))
        c.execute("INSERT INTO recording_events(recording_id, kind, detail) VALUES (%s,'PROXY_READY',%s)",
                  (rid, ("preview ready from the live capture: %d frames, joined in %.0f s" % (res.frames, res.elapsed)) if via_capture else
                   "proxy ready: %d frames, %.1fx real time" % (res.frames, (rec["duration_s"] or 0) / max(res.elapsed, 0.01))))
    return {"frames": res.frames, "elapsed_s": round(res.elapsed, 1), "from_live_capture": via_capture, "proxy_bytes": _fsize(final),
            "method": "live capture" if via_capture else ("parallel x%d" % s.proxy_parallel_workers if parallel_used else "single")}


def handle_chunk(job):
    """Preview of one part of a recording. Several can exist for the same recording."""
    s = get_settings()
    cid = job["payload"]["chunk_id"]
    try:
        with db.conn() as c:
            ch = c.execute("SELECT * FROM recording_chunks WHERE id=%s", (cid,)).fetchone()
            if not ch:
                return {"skipped": "chunk no longer wanted"}
            rec = c.execute("SELECT * FROM recordings WHERE id=%s", (ch["recording_id"],)).fetchone()
            if not rec or rec["state"] != "COMPLETE" or rec["generation"] != ch["generation"]:
                c.execute("DELETE FROM recording_chunks WHERE id=%s", (cid,))
                return {"skipped": "recording changed"}
            if rec["proxy_status"] == "ready" and rec["proxy_path"] and os.path.exists(rec["proxy_path"]):
                c.execute("DELETE FROM recording_chunks WHERE id=%s", (cid,))
                return {"skipped": "the full preview is already ready"}
            c.execute("UPDATE recording_chunks SET status='processing', error=NULL WHERE id=%s", (cid,))
        w0, wn, rid, gen = ch["start_frame"], ch["n_frames"], rec["id"], rec["generation"]
        if not disk_ok(2.0):
            raise Retryable("insufficient free disk space (< %.0f GB free)" % s.min_free_gb)
        src = _source_path(rec["rel_path"])
        if not src.exists():
            raise Retryable("source file not reachable on the NAS")
        s.ensure_dirs()
        tmp = s.tmp_dir / ("chunk_%d_%d.mp4.part" % (rid, cid))
        final = s.proxies_dir / ("%d_%d_c%d.mp4" % (rid, gen, cid))
        cmd = clipper.build_proxy_cmd(s.ffmpeg, ffmpeg_version_major_minor(s.ffmpeg), str(src), tmp, rec_info(rec),
                                      s.proxy_height, s.proxy_crf, s.audio_mode, preset=s.chunk_preset,
                                      audio_kbps=s.proxy_audio_kbps, audio_ch=s.proxy_audio_channels, lowres=s.proxy_lowres,
                                      start_frame=w0, n_frames=wn)
        res = run_ffmpeg(cmd, wn, _hb(job["id"]), _cancel_check(job["id"]))
        if res.cancelled:
            _rm(tmp)
            raise Cancelled()
        if res.rc != 0:
            _rm(tmp)
            _classify(res)
        if res.frames != wn:       # a chunk must hold exactly the frames asked for, or its times would not line up with the original
            _rm(tmp)
            raise Fatal("chunk preview came out with %d frames instead of %d; use the full recording" % (res.frames, wn))
        with db.conn() as c:
            cur = c.execute("SELECT generation FROM recordings WHERE id=%s", (rid,)).fetchone()
            if not cur or cur["generation"] != gen or not c.execute("SELECT 1 FROM recording_chunks WHERE id=%s", (cid,)).fetchone():
                _rm(tmp)
                return {"skipped": "source changed or chunk no longer wanted"}
            os.replace(str(tmp), str(final))
            c.execute("UPDATE recording_chunks SET status='ready', path=%s, error=NULL, last_used_at=now() WHERE id=%s", (str(final), cid))
            _drop_chunks(c, rid, only_inside=(w0, w0 + wn), keep_id=cid)        # smaller chunks this one now contains
            fps = (rec["fps_num"] / rec["fps_den"]) or 25
            c.execute("INSERT INTO recording_events(recording_id, kind, detail) VALUES (%s,'PROXY_READY',%s)",
                      (rid, "chunk preview ready: frames %d-%d, %.1fx real time" % (w0, w0 + wn - 1, (wn / fps) / max(res.elapsed, 0.01))))
        return {"frames": res.frames, "elapsed_s": round(res.elapsed, 1), "chunk": [w0, wn], "proxy_bytes": _fsize(final), "method": "window"}
    except Retryable:
        with db.conn() as c:
            c.execute("UPDATE recording_chunks SET status='queued' WHERE id=%s AND status='processing'", (cid,))
        raise
    except Exception as e:
        with db.conn() as c:
            c.execute("UPDATE recording_chunks SET status='failed', error=%s WHERE id=%s AND status<>'ready'", (str(e)[:300], cid))
        raise


def _edge_ref(rec, frame):
    """Where a frame of this recording can be found in its preview: (file, position inside the file), or None."""
    if rec["proxy_status"] == "ready" and rec["proxy_path"] and os.path.exists(rec["proxy_path"]):
        return rec["proxy_path"], frame
    with db.conn() as c:
        ch = c.execute("SELECT path, start_frame FROM recording_chunks WHERE recording_id=%s AND generation=%s AND status='ready' "
                       "AND start_frame<=%s AND start_frame+n_frames>%s ORDER BY id DESC LIMIT 1", (rec["id"], rec["generation"], frame, frame)).fetchone()
    if ch and ch["path"] and os.path.exists(ch["path"]):
        return ch["path"], frame - ch["start_frame"]
    return None


# ------------------------------------------------------------------ export
def _probe_output(path):
    import subprocess
    s = get_settings()
    p = subprocess.run([s.ffprobe, "-v", "error", "-count_packets", "-show_entries",
                        "stream=codec_type,codec_name,pix_fmt,width,height,r_frame_rate,avg_frame_rate,nb_read_packets,duration,sample_rate,channels",
                        "-of", "json", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    return json.loads(p.stdout or b"{}").get("streams", [])


def validate_output(path, ex, fps, expected_frames=None):
    probs, info = [], {}
    expected_frames = expected_frames or ex["n_frames"]
    st = _probe_output(path)
    v = next((x for x in st if x.get("codec_type") == "video"), None)
    a = next((x for x in st if x.get("codec_type") == "audio"), None)
    w, h = {"landscape": (1920, 1080), "vertical": (1080, 1920), "square": (1080, 1080)}[ex["preset"]]
    if not v:
        return ["no video stream"], info
    nb = int(v.get("nb_read_packets") or 0)
    info.update({"frames": nb, "size": "%sx%s" % (v.get("width"), v.get("height")), "codec": v.get("codec_name")})
    if nb != expected_frames:
        probs.append("frame count %d != expected %d" % (nb, expected_frames))
    if (v.get("width"), v.get("height")) != (w, h):
        probs.append("size %sx%s != %dx%d" % (v.get("width"), v.get("height"), w, h))
    if v.get("codec_name") != "h264" or v.get("pix_fmt") != "yuv420p":
        probs.append("not H.264 yuv420p")
    # r_frame_rate is only ffprobe's guess from the timestamps and can read as double the real rate (e.g. 60/1 for a 30 fps file);
    # avg_frame_rate is the true average. The frame-count and A/V length checks already catch genuine rate problems.
    try:
        rate = Fraction(v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1")
    except (ValueError, ZeroDivisionError):
        rate = Fraction(0)
    info["fps"] = str(rate)
    if abs(rate - fps) > Fraction(1, 1000):
        probs.append("frame rate %s != %s" % (v.get("avg_frame_rate") or v.get("r_frame_rate"), fps))
    if a:
        vd, ad = float(v.get("duration") or 0), float(a.get("duration") or 0)
        info["av_diff_ms"] = round(abs(vd - ad) * 1000, 1)
        if abs(vd - ad) > 1.5 / float(fps):
            probs.append("audio/video length differ by %.0f ms" % (abs(vd - ad) * 1000))
    else:
        info["audio"] = "none"
    return probs, info


def _prepare_branding(snap, preset, W, H, fps, lt_png):
    """Turn the frozen snapshot into the builder's dict; returns (dict, intro_frames)."""
    out = {"out_w": W, "out_h": H, "fps": str(fps)}
    intro_n = 0
    lg = snap.get("logo")
    if lg:
        if not os.path.exists(lg["path"]):
            raise branding_mod.BrandingError("logo file is missing on disk")
        out["logo"] = lg
    lt = snap.get("lower_third")
    if lt:
        x, y, _, _ = branding_mod.render_lower_third(lt["text"], lt, W, H, str(lt_png), vertical=(preset == "vertical"))
        out["lower_third"] = {"png": str(lt_png), "x": x, "y": y, "start_s": lt["start_s"], "duration_s": lt["duration_s"]}
    for kind in ("intro", "outro"):
        a = snap.get(kind)
        if a:
            if not os.path.exists(a["path"]):
                raise branding_mod.BrandingError("%s file is missing on disk" % kind)
            n = branding_mod.measure_clip_frames(a["path"], W, H, str(fps))
            out[kind] = {"path": a["path"], "frames": n, "has_audio": bool(a["has_audio"])}
            if kind == "intro":
                intro_n = n
    return out, intro_n


def handle_live_export(job, ex):
    """Instant (provisional) clip from the live capture of a recording that is still being written. Same cutting code and the same
    checks as a normal export; the source is the capture's finished segments, joined by a lossless copy."""
    import subprocess
    from .media import livepreview as LP
    s = get_settings()
    eid = ex["id"]
    sg = ex["segments"][0]
    rid, i0, n = sg["recording_id"], sg["first_frame"], sg["n_frames"]
    out = s.live_dir / str(rid)
    meta = _json_load(out / "meta.json")
    try:
        plan = LP.plan_clip(LP.read_frames(out), i0, i0 + n)
    except LP.NotCaptured as e:
        raise Retryable("the live capture has not reached the Out point yet: %s" % e)
    s.ensure_dirs()
    mode = meta.get("mode", "transcode")
    ext, fmt = ("mkv", "matroska") if mode == "copy" else ("mp4", "mp4")
    lst, cat = s.tmp_dir / ("live_%d.txt" % eid), s.tmp_dir / ("live_%d.%s.part" % (eid, ext))
    lst.write_text(LP.concat_list([out / x for x in plan["names"]]))
    r = subprocess.run([s.ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-f", fmt, str(cat)],
                       capture_output=True, timeout=300)
    _rm(lst)
    if r.returncode != 0:
        _rm(cat)
        raise Retryable("could not join the captured parts: %s" % r.stderr.decode(errors="replace")[-200:])
    fps = Fraction(ex["fps_num"], ex["fps_den"])
    tmp, final = s.tmp_dir / ("export_%d.mp4.part" % eid), s.exports_dir / ("%d.mp4" % eid)
    segments = [{"src": str(cat), "info": LP.mezz_info(meta), "in_frame": plan["in_local"], "n_frames": n,
                 "renumber": True}]      # joined capture parts have small timestamp gaps at their joins: number the frames by count
    cmd, total, _ = clipper.build_export_cmd(s.ffmpeg, ffmpeg_version_major_minor(s.ffmpeg), segments, tmp, ex["preset"], "h264", ex["crop_pos"],
                                             s.seek_mode, s.audio_mode, 48000, s.export_crf, s.export_x264_preset, out_format="mp4")
    res = run_ffmpeg(cmd, total, _hb(job["id"]), _cancel_check(job["id"]))
    if res.cancelled or res.rc != 0:
        _rm(tmp)
        _rm(cat)
        if res.cancelled:
            raise Cancelled()
        _classify(res)
    probs, vinfo = validate_output(tmp, ex, fps)
    edge = {}
    if s.verify_edges and not probs:
        w, h = {"landscape": (1920, 1080), "vertical": (1080, 1920), "square": (1080, 1080)}[ex["preset"]]
        edge = edges.verify_edges(s.ffmpeg, str(tmp), fps, ex["preset"], ex["crop_pos"], {"proxy": str(cat), "idx": plan["in_local"], "fps": fps, "by_index": True},
                                  {"proxy": str(cat), "idx": plan["in_local"] + n - 1, "fps": fps, "by_index": True}, (w, h), first_pos=0, last_pos=n - 1)
        for k, v in edge.items():
            if v.get("ok") is False:
                probs.append("%s exported frame does not match the captured frame (best offset %s)" % (k, v.get("best_offset")))
    _rm(cat)
    validation = {"checks": vinfo, "edges": edge, "problems": probs, "seek_mode": s.seek_mode, "ffmpeg_seconds": round(res.elapsed, 1),
                  "provisional": ("cut from the live capture, which keeps the ORIGINAL picture and sound unchanged; a final clip is also re-cut from the finished file"
                                  if mode == "copy" else "cut from the live capture (re-encoded); the final-quality clip is made from the original when the recording is finished")}
    if probs:
        _rm(tmp)
        with db.conn() as c:
            c.execute("UPDATE exports SET validation=%s WHERE id=%s", (json.dumps(validation), eid))
        raise Fatal("output validation failed: " + "; ".join(probs))
    os.replace(str(tmp), str(final))
    size = final.stat().st_size
    cands, thumb = None, None
    try:
        cands = thumbs.generate_candidates(eid, final, fps, ex["preset"], 0, ex["n_frames"])
        thumb = str(thumbs.set_current_from(thumbs.thumb_dir(eid) / "cand_2.jpg", eid))
    except Exception:
        log.exception("thumbnail generation failed for export %s (export itself is fine)", eid)
    with db.conn() as c:
        c.execute("UPDATE exports SET state='ready', output_path=%s, output_size=%s, validation=%s, error=NULL, finished_at=now(), "
                  "thumbnail_candidates=%s, thumbnail_path=%s, thumbnail_source=%s, thumbnail_frame=%s WHERE id=%s",
                  (str(final), size, json.dumps(validation), json.dumps(cands) if cands else None, thumb, "auto" if thumb else None,
                   cands[1]["frame"] if cands else None, eid))
        from . import audit
        audit.log(c, "export.ready", target_type="export", target_id=eid, detail={"frames": total, "size": size, "provisional": True})
    return {"export_id": eid, "size": size, "provisional": True}


def _json_load(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return {}


def _sources_for(segs_db):
    """Check and open the source files of planned segments (same rules as a normal export). Returns the builder's segment list."""
    out = []
    with db.conn() as c:
        recs = []
        for sg in segs_db:
            r = c.execute("SELECT * FROM recordings WHERE id=%s", (sg["recording_id"],)).fetchone()
            if not r or r["state"] != "COMPLETE" or r["generation"] != sg["generation"]:
                raise Fatal("source recording changed or is no longer complete (%s)" % (r["filename"] if r else sg["recording_id"]))
            recs.append(r)
    for sg, r in zip(segs_db, recs):
        src = _source_path(r["rel_path"])
        try:
            st = os.stat(src)
        except OSError as e:
            raise Retryable("source not reachable on the NAS: %s" % e)
        if st.st_size != r["size_bytes"] or st.st_mtime_ns != r["mtime_ns"]:
            raise Fatal("source file %s changed since it was indexed" % r["filename"])
        out.append({"src": str(src), "info": rec_info(r), "in_frame": sg["local_in"], "n_frames": sg["n_frames"]})
    return out


def handle_stacked_export(job, ex, segments_a, fps):
    """Clip A (top) + explanation row + clip B (bottom), 1080x1920. Same cutting code, checks and thumbnails as a normal export;
    the first/last-frame match against a single source is skipped because the picture is a composition of two clips."""
    s = get_settings()
    eid, st = ex["id"], ex["stack"]
    segments_b = _sources_for(st["segments_b"]) if st.get("segments_b") else []
    side = st.get("layout") == "side"
    if side:
        _, text_w, _, _ = stacked_mod.side_geometry(st["left_pct"], st["split_pct"], bool(segments_b))
        txt_w, txt_h, out_w, out_h, pst = text_w, stacked_mod.OH, stacked_mod.OW, stacked_mod.OH, "landscape"
    else:
        _, txt_h, _ = stacked_mod.band_heights(st["top_pct"], st["text_pct"])
        txt_w, out_w, out_h, pst = stacked_mod.W, stacked_mod.W, stacked_mod.H, "vertical"
    s.ensure_dirs()
    tmp, final = s.tmp_dir / ("export_%d.mp4.part" % eid), s.exports_dir / ("%d.mp4" % eid)
    txt_png, lt_png = s.tmp_dir / ("stk_%d.png" % eid), s.tmp_dir / ("lt_%d.png" % eid)
    bdict, intro_n = None, 0
    try:
        lines = st.get("text_lines") or [{"text": st.get("text", ""), "color": st.get("text_color", "#ffffff"), "size": 1}]
        font_px = branding_mod.render_text_block(lines, txt_w, txt_h, str(txt_png), st.get("bg_color", "#5b2fd1"), st.get("bg_color2"),
                                                 st.get("text_align", "center"))
        if ex["branding"]:
            bdict, intro_n = _prepare_branding(ex["branding"], pst, out_w, out_h, fps, lt_png)
        cmd, total, info = stacked_mod.build_stacked_cmd(
            s.ffmpeg, ffmpeg_version_major_minor(s.ffmpeg), segments_a, segments_b, st, txt_png, tmp, fps, s.seek_mode, s.audio_mode, 48000,
            s.export_crf, s.export_x264_preset, out_format="mp4", branding=bdict)
    except (branding_mod.BrandingError, stacked_mod.StackError) as e:
        _rm(txt_png)
        _rm(lt_png)
        raise Fatal("stacked layout problem: %s" % e)
    with db.conn() as c:
        c.execute("UPDATE exports SET main_start_frame=%s, total_frames=%s WHERE id=%s", (intro_n, total, eid))
    res = run_ffmpeg(cmd, total, _hb(job["id"]), _cancel_check(job["id"]))
    _rm(txt_png)
    _rm(lt_png)
    if res.cancelled:
        _rm(tmp)
        raise Cancelled()
    if res.rc != 0:
        _rm(tmp)
        _classify(res)
    probs, vinfo = validate_output(tmp, ex, fps, total)
    validation = {"checks": vinfo, "edges": {}, "problems": probs, "seek_mode": s.seek_mode, "ffmpeg_seconds": round(res.elapsed, 1),
                  "branding": bool(bdict), "intro_frames": intro_n, "outro_frames": (bdict or {}).get("outro", {}).get("frames", 0) if bdict else 0,
                  "stacked": dict(info, text_font_px=font_px,
                                  note="two clips composed; the first/last-frame comparison against one source does not apply")}
    if probs:
        _rm(tmp)
        with db.conn() as c:
            c.execute("UPDATE exports SET validation=%s WHERE id=%s", (json.dumps(validation), eid))
        raise Fatal("output validation failed: " + "; ".join(probs))
    os.replace(str(tmp), str(final))
    size = final.stat().st_size
    cands, thumb = None, None
    try:
        cands = thumbs.generate_candidates(eid, final, fps, ex["preset"], intro_n, info["main_frames"])
        thumb = str(thumbs.set_current_from(thumbs.thumb_dir(eid) / "cand_2.jpg", eid))
    except Exception:
        log.exception("thumbnail generation failed for export %s (export itself is fine)", eid)
    with db.conn() as c:
        c.execute("UPDATE exports SET state='ready', output_path=%s, output_size=%s, validation=%s, error=NULL, "
                  "finished_at=now(), thumbnail_candidates=%s, thumbnail_path=%s, thumbnail_source=%s, thumbnail_frame=%s "
                  "WHERE id=%s", (str(final), size, json.dumps(validation), json.dumps(cands) if cands else None, thumb,
                                  "auto" if thumb else None, cands[1]["frame"] if cands else None, eid))
        from . import audit
        audit.log(c, "export.ready", target_type="export", target_id=eid, detail={"frames": total, "size": size, "stacked": True})
    return {"export_id": eid, "size": size, "stacked": True}


def handle_export(job):
    s = get_settings()
    eid = job["payload"]["export_id"]
    with db.conn() as c:
        ex = c.execute("SELECT * FROM exports WHERE id=%s", (eid,)).fetchone()
        if not ex or ex["state"] in ("cancelled", "expired"):
            return {"skipped": "export cancelled"}
        c.execute("UPDATE exports SET state='running', error=NULL WHERE id=%s", (eid,))
    if ex["source_kind"] == "live":
        return handle_live_export(job, ex)
    segs_db = ex["segments"]
    infos, segments, recs = [], [], []
    with db.conn() as c:
        for sg in segs_db:
            r = c.execute("SELECT * FROM recordings WHERE id=%s", (sg["recording_id"],)).fetchone()
            if not r or r["state"] != "COMPLETE" or r["generation"] != sg["generation"]:
                raise Fatal("source recording changed or is no longer complete (%s)" % (r["filename"] if r else sg["recording_id"]))
            recs.append(r)
    if not disk_ok(1.0):
        raise Retryable("insufficient free disk space (< %.0f GB free)" % s.min_free_gb)
    for sg, r in zip(segs_db, recs):
        src = _source_path(r["rel_path"])
        try:
            st = os.stat(src)
        except OSError as e:
            raise Retryable("source not reachable on the NAS: %s" % e)
        if st.st_size != r["size_bytes"] or st.st_mtime_ns != r["mtime_ns"]:
            raise Fatal("source file %s changed since it was indexed" % r["filename"])
        segments.append({"src": str(src), "info": rec_info(r), "in_frame": sg["local_in"], "n_frames": sg["n_frames"]})
    fps = Fraction(ex["fps_num"], ex["fps_den"])
    if ex.get("stack"):
        return handle_stacked_export(job, ex, segments, fps)
    s.ensure_dirs()
    tmp = s.tmp_dir / ("export_%d.mp4.part" % eid)
    final = s.exports_dir / ("%d.mp4" % eid)
    W, H = {"landscape": (1920, 1080), "vertical": (1080, 1920), "square": (1080, 1080)}[ex["preset"]]
    bdict, intro_n = None, 0
    lt_png = s.tmp_dir / ("lt_%d.png" % eid)
    if ex["branding"]:
        try:
            bdict, intro_n = _prepare_branding(ex["branding"], ex["preset"], W, H, fps, lt_png)
        except branding_mod.BrandingError as e:
            raise Fatal("branding problem: %s" % e)
    cmd, total, _ = clipper.build_export_cmd(
        s.ffmpeg, ffmpeg_version_major_minor(s.ffmpeg), segments, tmp, ex["preset"], "h264", ex["crop_pos"],
        s.seek_mode, s.audio_mode, 48000, s.export_crf, s.export_x264_preset,
        force_fps=str(fps) if len(segments) > 1 else None, out_format="mp4", branding=bdict)
    with db.conn() as c:
        c.execute("UPDATE exports SET main_start_frame=%s, total_frames=%s WHERE id=%s", (intro_n, total, eid))
    res = run_ffmpeg(cmd, total, _hb(job["id"]), _cancel_check(job["id"]))
    _rm(lt_png)
    if res.cancelled:
        _rm(tmp)
        raise Cancelled()
    if res.rc != 0:
        _rm(tmp)
        _classify(res)
    probs, vinfo = validate_output(tmp, ex, fps, total)
    edge = {}
    if s.verify_edges and not probs:
        first = last = None
        r0, r1 = recs[0], recs[-1]
        ref0 = _edge_ref(r0, segs_db[0]["local_in"])
        ref1 = _edge_ref(r1, segs_db[-1]["local_in"] + segs_db[-1]["n_frames"] - 1)
        if ref0:
            first = {"proxy": ref0[0], "idx": ref0[1], "fps": fps}
        if ref1:
            last = {"proxy": ref1[0], "idx": ref1[1], "fps": fps}
        edge = edges.verify_edges(s.ffmpeg, str(tmp), fps, ex["preset"], ex["crop_pos"], first, last, (W, H),
                                  first_pos=intro_n, last_pos=intro_n + ex["n_frames"] - 1)
        for k, v in edge.items():
            if v.get("ok") is False:
                probs.append("%s exported frame does not match source frame (best offset %s)" % (k, v.get("best_offset")))
    validation = {"checks": vinfo, "edges": edge, "problems": probs, "seek_mode": s.seek_mode,
                  "ffmpeg_seconds": round(res.elapsed, 1), "branding": bool(bdict), "intro_frames": intro_n,
                  "outro_frames": (bdict or {}).get("outro", {}).get("frames", 0) if bdict else 0}
    if probs:
        _rm(tmp)
        with db.conn() as c:
            c.execute("UPDATE exports SET validation=%s WHERE id=%s", (json.dumps(validation), eid))
        raise Fatal("output validation failed: " + "; ".join(probs))
    os.replace(str(tmp), str(final))
    size = final.stat().st_size
    cands, thumb = None, None
    try:
        cands = thumbs.generate_candidates(eid, final, fps, ex["preset"], intro_n, ex["n_frames"])
        thumb = str(thumbs.set_current_from(thumbs.thumb_dir(eid) / "cand_2.jpg", eid))
    except Exception:
        log.exception("thumbnail generation failed for export %s (export itself is fine)", eid)
    with db.conn() as c:
        c.execute("UPDATE exports SET state='ready', output_path=%s, output_size=%s, validation=%s, error=NULL, "
                  "finished_at=now(), thumbnail_candidates=%s, thumbnail_path=%s, thumbnail_source=%s, thumbnail_frame=%s "
                  "WHERE id=%s", (str(final), size, json.dumps(validation), json.dumps(cands) if cands else None, thumb,
                                  "auto" if thumb else None, cands[1]["frame"] if cands else None, eid))
        from . import audit
        audit.log(c, "export.ready", target_type="export", target_id=eid, detail={"frames": total, "size": size})
    return {"export_id": eid, "size": size}


def _rm(p):
    try:
        os.remove(str(p))
    except OSError:
        pass


class Deferred(Exception):
    def __init__(self, seconds, msg):
        super().__init__(msg)
        self.seconds = seconds


def handle_publish(job):
    from .publishing import publisher
    try:
        return publisher.execute(job["payload"]["publication_id"], _cancel_check(job["id"]), lambda f: _hb(job["id"])(f))
    except publisher.JobRetry as e:
        raise Retryable(str(e))
    except publisher.JobFail as e:
        raise Fatal(str(e))
    except publisher.JobDefer as e:
        raise Deferred(e.seconds, str(e))
    except publisher.JobCancelled:
        raise Cancelled()


def handle_livepreview(job):
    """Live capture of a recording that is still being written. Runs for as long as the file keeps growing (dedicated worker thread).
    Mode 'copy' keeps the ORIGINAL picture and sound (frame-exact only for closed-GOP or intra-only streams: checked on the first parts, and on
    failure, or a nearly full disk, it restarts in 'transcode' mode, a re-encoded copy). See media/livepreview.py and docs/GROWING_FILES.md."""
    from .media import livepreview as LP
    s = get_settings()
    rid = job["payload"]["recording_id"]
    with db.conn() as c:
        rec = c.execute("SELECT id, rel_path, state, live_selected FROM recordings WHERE id=%s", (rid,)).fetchone()
    if not rec or rec["state"] != "UNSTABLE":
        return {"skipped": "recording is not being written"}
    if not s.live_record_all and not rec["live_selected"]:
        return {"skipped": "not chosen for live recording"}
    src = _source_path(rec["rel_path"])
    if not src.exists():
        raise Retryable("source file not reachable on the NAS")
    head = None
    for _ in range(6):                                   # a file only seconds old may not have its header yet
        try:
            head = LP.probe_header(s.ffprobe, src)
        except Exception:
            head = None
        if head:
            break
        time.sleep(5)
    if not head:
        raise Retryable("the recording's header cannot be read yet")
    want = s.live_capture_mode
    mode = "transcode" if want == "transcode" else "copy"
    if mode == "copy" and not disk_ok(5.0):
        if want == "copy":
            raise Retryable("not enough free disk space for copy mode")
        mode = "transcode"
    ffver = ffmpeg_version_major_minor(s.ffmpeg)
    while True:
        res = _capture_pass(job, s, src, s.live_dir / str(rid), head, mode, want, ffver)
        if res != "fallback":
            return res
        mode = "transcode"


def _capture_pass(job, s, src, out, head, mode, want, ffver):
    import json as _json
    import shutil
    import subprocess
    from .media import livepreview as LP
    shutil.rmtree(str(out), ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    if mode == "copy":
        (out / "cap").mkdir()
    meta = {"start_tc": head["tc"], "fps": head["fps"], "info": head["info"], "mode": mode, "started_at": time.time(), "verified": mode != "copy"}
    (out / "meta.json").write_text(_json.dumps(meta))
    cmd = LP.build_cmd(s.ffmpeg, src, out, s.live_preview_segment_s, s.live_preview_idle_s, s.live_preview_height, ffver=ffver,
                       crf=s.live_preview_crf, mode=mode)
    fallback, last_disk = None, time.time()
    with open(str(out / "ffmpeg.log"), "wb") as lg:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=lg)
        try:
            while proc.poll() is None:
                time.sleep(2)
                segs = LP.update_frames(out, s.ffprobe, mode)["segments"]        # exact frame position of every finished part
                try:                                                              # instant clips waiting for their Out to be captured
                    from .services_pending import resolve_waiting
                    resolve_waiting(instant_for=int(job["payload"]["recording_id"]))
                except Exception:
                    log.exception("instant waiting clips failed")
                if mode == "transcode" and segs and "mezz" not in meta:
                    meta["mezz"] = LP.probe_mezz(s.ffprobe, out / segs[0]["name"])
                    (out / "meta.json").write_text(_json.dumps(meta))
                if mode == "copy" and not meta["verified"] and len(segs) >= 3:
                    if any(a != b for a, b in (LP.verify_copy(s.ffprobe, out / x["name"]) for x in segs[1:3])):
                        fallback = "the stream has open GOPs, so copied parts would lose frames"
                    else:
                        meta["verified"] = True
                        (out / "meta.json").write_text(_json.dumps(meta))
                if mode == "copy" and not fallback and time.time() - last_disk > 30:
                    last_disk = time.time()
                    if not disk_ok(2.0):
                        fallback = "the disk is nearly full"
                if fallback:
                    proc.terminate()
                    break
                with db.conn() as c:
                    if jobs.is_cancel_requested(c, job["id"]):
                        proc.terminate()
                        raise Cancelled()
        finally:
            if proc.poll() is None:
                proc.kill()
    if fallback:
        if want == "copy":
            raise Fatal("copy mode is not frame-exact here: %s. Use AIRCAST_LIVE_CAPTURE_MODE=auto or transcode" % fallback)
        log.warning("live capture of %s: %s. Switching to the re-encoded capture", src.name, fallback)
        return "fallback"
    LP.update_frames(out, s.ffprobe, mode)
    try:                                   # lets the preview job know the capture saw the whole file (media/promote.py checks this before using it)
        meta["ended_at"], meta["src_size"] = time.time(), os.stat(str(src)).st_size
        (out / "meta.json").write_text(_json.dumps(meta))
    except OSError:
        pass
    n = len(LP.parse_list((out / "segments.csv").read_text() if (out / "segments.csv").exists() else ""))
    if n == 0 and proc.returncode not in (0, None):
        tail = (out / "ffmpeg.log").read_text(errors="replace")[-300:].strip()
        raise Retryable("live capture could not start: %s" % (tail.splitlines()[-1] if tail else "unknown error"))
    return {"segments": n, "mode": mode}


HANDLERS = {"proxy": handle_proxy, "export": handle_export, "publish": handle_publish, "livepreview": handle_livepreview}


def _finish_export_state(c, job, state, error=None):
    if job["type"] == "export":
        c.execute("UPDATE exports SET state=%s, error=%s, finished_at=CASE WHEN %s IN ('failed','cancelled') THEN now() ELSE finished_at END "
                  "WHERE id=%s", (state, error, state, job["payload"]["export_id"]))


def run_job(job):
    h = HANDLERS[job["type"]]
    ctx = AL.begin(job, db)                   # preview jobs only: the activity log (data/logs/proxy_activity.log)
    mx = MX.proxy_begin(job, WORKER_ID)       # preview jobs only: the Metrics tab (queue wait, start, end, size)
    try:
        result = h(job)
        with db.conn() as c:
            jobs.succeed(c, job["id"], result)
        r = result if isinstance(result, dict) else {}
        AL.end(ctx, "DONE", frames=r.get("frames"), method=r.get("method"))
        MX.proxy_end(mx, "succeeded", r)
    except Deferred as e:
        AL.end(ctx, "DEFER", note=str(e))
        MX.proxy_end(mx, "deferred", error=str(e))
        with db.conn() as c:
            jobs.defer(c, job["id"], e.seconds, str(e))
    except Cancelled:
        AL.end(ctx, "CANCEL")
        MX.proxy_end(mx, "cancelled")
        with db.conn() as c:
            jobs.mark_cancelled(c, job["id"])
            _finish_export_state(c, job, "cancelled")
            if job["type"] == "proxy" and job["payload"].get("chunk_id"):
                c.execute("DELETE FROM recording_chunks WHERE id=%s AND status<>'ready'", (job["payload"]["chunk_id"],))
            elif job["type"] == "proxy":
                c.execute("UPDATE recordings SET proxy_status='none' WHERE id=%s AND proxy_status='processing'", (job["payload"]["recording_id"],))
    except Retryable as e:
        with db.conn() as c:
            outcome = jobs.fail(c, job["id"], str(e), True)
            AL.end(ctx, "FAIL" if outcome == "failed" else "RETRY", error=str(e))
            MX.proxy_end(mx, "failed" if outcome == "failed" else "retry", error=str(e))
            if outcome == "failed":
                _finish_export_state(c, job, "failed", str(e))
                _proxy_failed(c, job, str(e))
                _publication_failed(c, job, str(e))
            else:
                _finish_export_state(c, job, "queued", "will retry: " + str(e))
    except Fatal as e:
        AL.end(ctx, "FAIL", error=str(e))
        MX.proxy_end(mx, "failed", error=str(e))
        with db.conn() as c:
            jobs.fail(c, job["id"], str(e), False)
            _finish_export_state(c, job, "failed", str(e))
            _proxy_failed(c, job, str(e))
    except Exception as e:      # noqa
        log.exception("job %s crashed", job["id"])
        AL.end(ctx, "FAIL", error="internal error: %s" % e)
        MX.proxy_end(mx, "failed", error="internal error: %s" % e)
        with db.conn() as c:
            jobs.fail(c, job["id"], "internal error: %s" % e, False)
            _finish_export_state(c, job, "failed", "internal error: %s" % e)
            _proxy_failed(c, job, "internal error")
            _publication_failed(c, job, "internal error: %s" % e)


def _publication_failed(c, job, err):
    if job["type"] == "publish":
        c.execute("UPDATE publications SET state='failed', finished_at=now(), error_class=COALESCE(error_class,'internal'), last_error=%s "
                  "WHERE id=%s AND state IN ('queued','running')", (err[:500], job["payload"]["publication_id"]))


def _proxy_failed(c, job, err):
    if job["type"] == "proxy" and job["payload"].get("chunk_id"):
        c.execute("UPDATE recording_chunks SET status='failed', error=%s WHERE id=%s AND status<>'ready'", (err[:300], job["payload"]["chunk_id"]))
    elif job["type"] == "proxy":
        c.execute("UPDATE recordings SET proxy_status='failed', proxy_error=%s WHERE id=%s",
                  (err[:300], job["payload"]["recording_id"]))


def _loop(stop, only=None, chunks_only=False):
    while not stop.is_set():
        try:
            with db.conn() as c:
                job = jobs.claim(c, WORKER_ID, only, chunks_only)
        except Exception:
            log.exception("claim failed")
            stop.wait(3)
            continue
        if not job:
            stop.wait(1.0)
            continue
        log.info("job %s (%s) started", job["id"], job["type"])
        run_job(job)
        log.info("job %s finished", job["id"])


def _maintenance(stop):
    s = get_settings()
    last_px = 0.0
    while not stop.is_set():
        try:
            with db.conn() as c:
                c.execute("INSERT INTO workers(id, kind, hostname, info) VALUES (%s,'worker',%s,%s) "
                          "ON CONFLICT (id) DO UPDATE SET heartbeat_at=now(), info=EXCLUDED.info",
                          (WORKER_ID, HOST, json.dumps({"version": VERSION, "threads": s.max_concurrent_ffmpeg,
                                                        "free_gb": round(free_gb(), 1)})))
                c.execute("UPDATE jobs SET heartbeat_at=now() WHERE state='running' AND locked_by=%s", (WORKER_ID,))
                n = jobs.requeue_stale(c, s.job_lease_s)
                if n:
                    log.warning("recovered %d stale job(s)", n)
                    c.execute("UPDATE exports SET state='queued' WHERE state='running' AND job_id IN "
                              "(SELECT id FROM jobs WHERE state='queued')")
                    c.execute("UPDATE publications SET state='queued' WHERE state='running' AND job_id IN (SELECT id FROM jobs WHERE state='queued')")
                c.execute("DELETE FROM workers WHERE heartbeat_at < now() - interval '1 day'")
                _expire_exports(c, s)
                _expire_live(c, s)
                if time.time() - last_px > 600:      # every 10 minutes is plenty for disk clean-up
                    last_px = time.time()
                    try:
                        from .media import strip as _strip      # picture strip / waveform / skim video not used for strip_keep_days
                        _strip.expire(s.thumbs_dir, s.strip_keep_days, {x["id"] for x in c.execute("SELECT id FROM recordings").fetchall()})
                    except Exception:
                        log.exception("cleaning the picture strip cache failed")
                    _expire_proxies(c, s)
                    _expire_chunks(c, s)
                    _expire_index(c, s)
                    MX.backfill_sizes(c)                 # Metrics tab: sizes of previews made before it existed
                    MX.purge(c, s.metrics_keep_days)
        except Exception:
            log.exception("maintenance failed")
        stop.wait(15)


def _expire_live(c, s):
    """Remove live-preview folders of recordings that are no longer being written (finished more than 6 hours ago) or gone."""
    import shutil
    if not s.live_dir.exists():
        return
    for d in s.live_dir.iterdir():
        if not d.is_dir() or time.time() - d.stat().st_mtime < 6 * 3600:
            continue
        try:
            rid = int(d.name)
        except ValueError:
            continue
        r = c.execute("SELECT state FROM recordings WHERE id=%s", (rid,)).fetchone()
        if not r or r["state"] != "UNSTABLE":
            shutil.rmtree(str(d), ignore_errors=True)


def _expire_proxies(c, s):
    """Delete preview files nobody has opened for proxy_keep_days. The recording stays; its preview is rebuilt the next time an
    editor opens it. Skipped while an export is queued or running (the export compares its first/last frame with the preview)."""
    if s.proxy_keep_days <= 0:
        return
    if c.execute("SELECT 1 FROM jobs WHERE type='export' AND state IN ('queued','running') LIMIT 1").fetchone():
        return
    rows = c.execute("SELECT id, proxy_path FROM recordings WHERE proxy_status='ready' AND "
                     "COALESCE(proxy_last_used_at, updated_at) < now() - make_interval(days => %s)", (s.proxy_keep_days,)).fetchall()
    for r in rows:
        _rm(r["proxy_path"] or "")
        c.execute("UPDATE recordings SET proxy_status='none', proxy_path=NULL WHERE id=%s", (r["id"],))
        c.execute("INSERT INTO recording_events(recording_id, kind, detail) VALUES (%s,'PROXY_REMOVED',%s)",
                  (r["id"], "preview not opened for %d days; it is rebuilt when someone opens the recording" % s.proxy_keep_days))
    if rows:
        log.info("removed %d unused preview file(s)", len(rows))


def _expire_chunks(c, s):
    """Delete chunk previews not opened for proxy_keep_days, and ones whose source file has since changed."""
    if c.execute("SELECT 1 FROM jobs WHERE type='export' AND state IN ('queued','running') LIMIT 1").fetchone():
        return
    q = ("SELECT ch.id, ch.path FROM recording_chunks ch JOIN recordings r ON r.id=ch.recording_id "
         "WHERE ch.generation <> r.generation" + (" OR COALESCE(ch.last_used_at, ch.created_at) < now() - make_interval(days => %d)" % int(s.proxy_keep_days) if s.proxy_keep_days > 0 else ""))
    rows = c.execute(q).fetchall()
    for r in rows:
        _rm(r["path"] or "")
        c.execute("DELETE FROM recording_chunks WHERE id=%s", (r["id"],))
    if rows:
        log.info("removed %d unused chunk preview(s)", len(rows))


def _expire_index(c, s):
    """Keep only today and the previous days of the index window. An expired recording leaves AirCast (its entry, preview file and
    thumbnails); the original MXF on the NAS is never touched. Clips and exports made from it stay (their link is cleared).
    Recordings an editor pulled in by hand (pinned) stay until removed by hand."""
    from .services_indexer import index_cutoff
    cutoff = index_cutoff(s)
    if cutoff is None:
        return
    if c.execute("SELECT 1 FROM jobs WHERE type='export' AND state IN ('queued','running') LIMIT 1").fetchone():
        return                                  # an export in progress may still read a recording; try again in 10 minutes
    rows = c.execute("SELECT id, proxy_path, generation FROM recordings WHERE recorded_at < %s AND NOT pinned", (cutoff,)).fetchall()
    if not rows:
        return
    ids = [r["id"] for r in rows]
    c.execute("DELETE FROM jobs WHERE type='proxy' AND state='queued' AND (payload->>'recording_id')::bigint = ANY(%s)", (ids,))
    for r in c.execute("SELECT path FROM recording_chunks WHERE recording_id = ANY(%s)", (ids,)).fetchall():
        _rm(r["path"] or "")
    for r in rows:
        _rm(r["proxy_path"] or "")
        for t in s.thumbs_dir.glob("rec-%d-g*.jpg" % r["id"]):
            _rm(t)
    c.execute("DELETE FROM recordings WHERE id = ANY(%s)", (ids,))
    log.info("index window: removed %d recording(s) older than %s from the index (NAS files untouched)", len(ids), cutoff.isoformat())


def _expire_exports(c, s):
    # a clip that still has a post waiting (scheduled, running or paused) is kept: the post needs its file
    rows = c.execute("SELECT id, output_path FROM exports e WHERE state='ready' AND finished_at < now() - make_interval(days => %s) "
                     "AND NOT EXISTS (SELECT 1 FROM publications p WHERE p.export_id=e.id AND p.state IN ('queued','running','waiting'))",
                     (s.export_retention_days,)).fetchall()
    for r in rows:
        _rm(r["output_path"] or "")
        shutil.rmtree(str(s.thumbs_dir / str(r["id"])), ignore_errors=True)
        c.execute("UPDATE exports SET state='expired', output_path=NULL, thumbnail_path=NULL WHERE id=%s", (r["id"],))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    if s.nas_require_readonly and nas_is_writable():
        log.error("NAS root %s is WRITABLE from this container. Mount it read-only (':ro') or set "
                  "AIRCAST_NAS_REQUIRE_READONLY=false for development.", s.nas_root)
        sys.exit(2)
    s.ensure_dirs()
    AL.write("WORKER_START", pid=os.getpid(), host=HOST)       # anything still "in progress" in the log before this line was interrupted
    for f in s.tmp_dir.glob("*.part"):
        _rm(f)
    with db.conn() as c:
        n = jobs.requeue_stale(c, s.job_lease_s, only_worker_prefix=HOST + "-")
        if n:
            log.warning("startup: recovered %d orphaned job(s) from a previous run on this host", n)
            c.execute("UPDATE exports SET state='queued' WHERE state='running' AND job_id IN (SELECT id FROM jobs WHERE state='queued')")
            c.execute("UPDATE publications SET state='queued' WHERE state='running' AND job_id IN (SELECT id FROM jobs WHERE state='queued')")
            c.execute("UPDATE recordings SET proxy_status='queued' WHERE proxy_status='processing'")
        MX.proxy_interrupted(c, HOST)             # Metrics tab: a run this host left unfinished before the restart
    stop = threading.Event()
    ths = [threading.Thread(target=_maintenance, args=(stop,), daemon=True)]
    ths += [threading.Thread(target=_loop, args=(stop,), daemon=True) for _ in range(max(1, s.max_concurrent_ffmpeg))]
    ths += [threading.Thread(target=_loop, args=(stop, None, True), daemon=True) for _ in range(max(0, s.preview_threads))]     # preview windows only
    if s.live_preview_enabled:
        ths += [threading.Thread(target=_loop, args=(stop, ["livepreview"]), daemon=True) for _ in range(max(1, s.live_preview_max))]
    from .publishing import metrics as pub_metrics          # reads views/likes back from the platforms (own thread: slow web calls)
    ths.append(threading.Thread(target=pub_metrics.loop, args=(stop,), daemon=True))
    for t in ths:
        t.start()
    log.info("worker %s up: %d job thread(s)", WORKER_ID, s.max_concurrent_ffmpeg)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
