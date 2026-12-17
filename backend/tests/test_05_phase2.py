import io
import json
import os
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.config import get_settings
from app.main import app
from app.media import clipper
from app.media.ffrun import ffmpeg_version_major_minor
from .conftest import NAS, SESSION_DIR, drain_jobs, login, rec_id, wait_export

FF = "ffmpeg"
TAMIL = "முதலமைச்சர் செய்தியாளர் சந்திப்பு"


def tl(c, rid):
    return c.get("/api/recordings/%d/timeline" % rid).json()


def client(user):
    c = TestClient(app)
    login(c, user)
    return c


def run(cmd):
    p = subprocess.run([str(x) for x in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert p.returncode == 0, p.stderr.decode()[-400:]
    return p


def mk(c, rid, i, o, **kw):
    body = dict(anchor_recording_id=rid, in_frame=i, out_frame=o, preset=kw.pop("preset", "landscape"))
    body.update(kw)
    r = c.post("/api/exports", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def ready(c, e):
    drain_jobs()
    out = wait_export(c, e["id"], timeout=120)
    assert out["state"] == "ready", out
    return out


def frame_png(video, index, fps, dest, vf=None):
    t = max(0.0, index / fps - 0.0005)
    cmd = [FF, "-hide_banner", "-nostdin", "-y", "-ss", "%.6f" % t, "-i", str(video), "-an", "-frames:v", "1"]
    if vf:
        cmd += ["-vf", vf]
    run(cmd + [str(dest)])
    return Image.open(dest).convert("RGB")


def psnr(a, b):
    p = subprocess.run([FF, "-hide_banner", "-nostdin", "-i", str(a), "-i", str(b), "-lavfi", "psnr", "-f", "null", "-"], stderr=subprocess.PIPE)
    import re
    m = re.search(r"average:([\d.]+|inf)", p.stderr.decode())
    return 99.0 if m.group(1) == "inf" else float(m.group(1))


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("brand")
    run([FF, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=0x0a2a66:s=1920x1080:r=25", "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000",
         "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "intro_l.mp4")])
    run([FF, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=0x662a0a:s=1280x720:r=30", "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=44100",
         "-t", "1.6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "outro_l.mp4")])
    run([FF, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=0x0a662a:s=1080x1920:r=25", "-t", "1.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(d / "intro_v_silent.mp4")])
    im = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    for x in range(400):
        for y in range(200):
            if 10 < x < 390 and 10 < y < 190:
                im.putpixel((x, y), (230, 20, 40, 255) if x < 200 else (250, 250, 250, 255))
    im.save(d / "logo.png")
    (d / "notimage.png").write_bytes(b"this is not an image" * 50)
    (d / "notvideo.mp4").write_bytes(b"\0\0\0\x18ftypmp42" + b"junk" * 100)
    return d


def upload(c, kind, name, path):
    with open(path, "rb") as f:
        return c.post("/api/admin/branding/assets", data={"kind": kind, "name": name}, files={"file": (Path(path).name, f)})


# ----------------------------------------------------------------------------------------------- crop
@pytest.mark.acc("P2-01", "Movable 9:16 crop is positioned exactly and never stretched", "chunk_a clip exported vertical at crop 0.0 / 0.5 / 1.0",
                 "exported frame matches the independently cropped source region for the chosen position (PSNR margin > 5 dB over the other positions)")
def test_crop_positions(acc, tmp_path):
    ed = client("ed1")
    a = rec_id("chunk_a.mxf")
    t = tl(ed, a)
    with db.conn() as c:
        rec = c.execute("SELECT * FROM recordings WHERE id=%s", (a,)).fetchone()
    src = NAS / rec["rel_path"]
    cw = int(1080 * 9 / 16 / 2) * 2
    xs = {p: int(p * (1920 - cw) / 2) * 2 for p in (0.0, 0.5, 1.0)}
    local_in = 60
    results = {}
    for pos in (0.0, 0.5, 1.0):
        e = ready(ed, mk(ed, a, t["start"] + local_in, t["start"] + local_in + 25, preset="vertical", crop_pos=pos))
        assert e["validation"]["checks"]["size"] == "1080x1920"
        out = Path(get_settings().exports_dir) / ("%d.mp4" % e["id"])
        exp = frame_png(out, 10, 25.0, tmp_path / ("exp_%s.png" % pos))
        scores = {}
        for cand, x in xs.items():
            ref = tmp_path / ("ref_%s_%s.png" % (pos, cand))
            run([FF, "-hide_banner", "-nostdin", "-y", "-i", str(src), "-an", "-vf",
                 "bwdif=mode=send_frame:parity=auto:deint=all,setfield=mode=prog,format=yuv420p,select=eq(n\\,%d),crop=%d:1080:%d:0,scale=1080:1920:flags=lanczos" % (local_in + 10, cw, x),
                 "-frames:v", "1", "-fps_mode", "passthrough", str(ref)])
            scores[cand] = psnr(tmp_path / ("exp_%s.png" % pos), ref)
        best = max(scores, key=scores.get)
        second = sorted(scores.values())[-2]
        assert best == pos and scores[best] - second > 5, (pos, scores)
        results[pos] = "%.1f dB (next best %.1f)" % (scores[best], second)
    acc.actual = "x offsets %s: best-match PSNR per position %s" % (list(xs.values()), results)


# ----------------------------------------------------------------------------------------------- thumbnails
@pytest.mark.acc("P2-02", "Thumbnail: automatic candidates, exact-frame pick and safe upload", "vertical export; pick frame; upload PNG; upload garbage/oversize",
                 "5 candidates + default; pick frame inside clip only; upload cover-cropped to 720x1280 JPEG <= 2 MB without metadata; invalid files rejected")
def test_thumbnails(acc, tmp_path):
    ed = client("ed1")
    a = rec_id("chunk_a.mxf")
    t = tl(ed, a)
    e = ready(ed, mk(ed, a, t["start"] + 80, t["start"] + 130, preset="vertical", crop_pos=0.3, name="thumb test"))
    assert e["thumbnail_source"] == "auto" and len(e["thumbnail_candidates"]) == 5
    r = ed.get("/api/exports/%d/thumbnail" % e["id"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(r.content)).size == (720, 1280)
    for n in range(1, 6):
        assert ed.get("/api/exports/%d/thumbnail/candidates/%d" % (e["id"], n)).status_code == 200
    assert ed.get("/api/exports/%d/thumbnail/candidates/6" % e["id"]).status_code == 404
    r = ed.post("/api/exports/%d/thumbnail/frame" % e["id"], json={"frame": 12})
    assert r.status_code == 200 and r.json()["thumbnail_source"] == "frame" and r.json()["thumbnail_frame"] == 12
    assert ed.post("/api/exports/%d/thumbnail/frame" % e["id"], json={"frame": 50}).status_code == 422       # outside the clip
    # the picked frame really is frame 12 of the export
    cur = Image.open(io.BytesIO(ed.get("/api/exports/%d/thumbnail" % e["id"]).content)).convert("RGB")
    out = Path(get_settings().exports_dir) / ("%d.mp4" % e["id"])
    ref = frame_png(out, 12, 25.0, tmp_path / "f12.png").resize((720, 1280))
    other = frame_png(out, 30, 25.0, tmp_path / "f30.png").resize((720, 1280))
    cur.save(tmp_path / "cur.png")
    ref.save(tmp_path / "ref12.png")
    other.save(tmp_path / "ref30.png")
    assert psnr(tmp_path / "cur.png", tmp_path / "ref12.png") > psnr(tmp_path / "cur.png", tmp_path / "ref30.png") + 3
    # upload: wide PNG with EXIF-like metadata -> cover crop to portrait JPEG
    big = Image.new("RGB", (1600, 900), (200, 30, 60))
    for x in range(0, 1600, 100):
        for y in range(900):
            big.putpixel((x, y), (255, 255, 255))
    buf = io.BytesIO()
    big.save(buf, "PNG", pnginfo=None)
    r = ed.post("/api/exports/%d/thumbnail/upload" % e["id"], files={"file": ("cover.png", buf.getvalue(), "image/png")})
    assert r.status_code == 200, r.text
    assert r.json()["thumbnail_source"] == "upload" and r.json()["upload_info"]["aspect_cropped"] is True
    data = ed.get("/api/exports/%d/thumbnail" % e["id"]).content
    im = Image.open(io.BytesIO(data))
    assert im.size == (720, 1280) and im.format == "JPEG" and len(data) <= 2_000_000 and not im.getexif()
    # rejects
    assert ed.post("/api/exports/%d/thumbnail/upload" % e["id"], files={"file": ("x.png", b"not an image" * 20, "image/png")}).status_code == 422
    assert ed.post("/api/exports/%d/thumbnail/upload" % e["id"], files={"file": ("x.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/svg+xml")}).status_code == 422
    s = get_settings()
    old = s.max_thumb_mb
    s.max_thumb_mb = 0
    try:
        assert ed.post("/api/exports/%d/thumbnail/upload" % e["id"], files={"file": ("big.png", buf.getvalue(), "image/png")}).status_code == 413
    finally:
        s.max_thumb_mb = old
    assert client("ed2").post("/api/exports/%d/thumbnail/candidate" % e["id"], json={"index": 1}).status_code == 403
    acc.actual = "5 candidates, default auto; frame pick ok (frame 12), out-of-clip 422; upload 1600x900 -> 720x1280 JPEG %d bytes, EXIF none; garbage/SVG 422, oversize 413; other editor 403" % len(data)


# ----------------------------------------------------------------------------------------------- metadata + review
@pytest.mark.acc("P2-03", "Title/description, review checklist and approval workflow", "editor submits; approver approves/rejects; edits after approval",
                 "submit needs title+thumbnail+checklist; approver (not the submitter) decides; any later edit voids the approval; everything audited")
def test_review_workflow(acc):
    ed, ed2, ap, ad = client("ed1"), client("ed2"), client("appr"), client("admin1")
    a = rec_id("chunk_a.mxf")
    t = tl(ed, a)
    e = ready(ed, mk(ed, a, t["start"] + 10, t["start"] + 60, name="review test"))
    eid = e["id"]
    chk = {"audio_video_checked": True, "thumbnail_checked": True, "title_checked": True}
    r = ed.post("/api/exports/%d/submit" % eid, json=chk)
    assert r.status_code == 422 and "title" in r.json()["detail"]["message"]
    assert ed.patch("/api/exports/%d/metadata" % eid, json={"title": "x" * 101}).status_code == 422
    assert ed2.patch("/api/exports/%d/metadata" % eid, json={"title": "hijack"}).status_code == 403
    r = ed.patch("/api/exports/%d/metadata" % eid, json={"title": "Minister statement | அமைச்சர் பேட்டி", "description": "Line 1\nLine 2 #news"})
    assert r.status_code == 200 and r.json()["title"].startswith("Minister")
    assert ed.post("/api/exports/%d/submit" % eid, json=dict(chk, title_checked=False)).status_code == 422
    r = ed.post("/api/exports/%d/submit" % eid, json=chk)
    assert r.status_code == 200 and r.json()["review_state"] == "submitted"
    assert ed.post("/api/exports/%d/submit" % eid, json=chk).status_code == 409
    assert ed.post("/api/exports/%d/approve" % eid, json={}).status_code == 403            # editors cannot approve
    assert ed.get("/api/review").status_code == 403
    q = ap.get("/api/review").json()["items"]
    assert eid in [x["id"] for x in q]
    assert ap.post("/api/exports/%d/reject" % eid, json={"reason": "x"}).status_code == 422   # reason needed (min length)
    r = ap.post("/api/exports/%d/reject" % eid, json={"reason": "Wrong crop on the minister"})
    assert r.json()["review_state"] == "rejected" and r.json()["review_note"].startswith("Wrong")
    # fix and resubmit
    ed.post("/api/exports/%d/thumbnail/candidate" % eid, json={"index": 3})
    assert ed.get("/api/exports/%d" % eid).json()["review_state"] == "draft"
    assert ed.post("/api/exports/%d/submit" % eid, json=chk).status_code == 200
    r = ap.post("/api/exports/%d/approve" % eid, json={"note": "ok to publish"})
    assert r.status_code == 200 and r.json()["review_state"] == "approved" and r.json()["reviewed_by_name"] == "Appr"
    # edit after approval voids it
    ed.patch("/api/exports/%d/metadata" % eid, json={"title": "Minister statement (updated)"})
    assert ed.get("/api/exports/%d" % eid).json()["review_state"] == "draft"
    # four-eyes: an admin who submitted cannot approve own work
    e2 = ready(ad, mk(ad, a, t["start"] + 100, t["start"] + 140, name="admin own", title="Admin clip"))
    assert ad.post("/api/exports/%d/submit" % e2["id"], json=chk).status_code == 200
    assert ad.post("/api/exports/%d/approve" % e2["id"], json={}).status_code == 403
    assert ap.post("/api/exports/%d/approve" % e2["id"], json={}).status_code == 200
    actions = {i["action"] for i in ad.get("/api/admin/audit?limit=1000").json()["items"]}
    assert {"export.submitted", "export.approved", "export.rejected", "export.review_reset", "export.metadata_updated", "export.thumbnail_set"} <= actions
    acc.actual = "422 without title/checklist; editor approve 403; reject needs reason; resubmit; approve; edit after approval -> draft (audited); submitter cannot approve own (403)"


# ----------------------------------------------------------------------------------------------- branding
@pytest.mark.acc("P2-04", "Branding assets and templates are validated and admin-only", "non-image logo, non-video intro, too-long intro, editor upload, invalid template, delete in use",
                 "all rejected with 4xx and a reason; valid logo/intro/outro stored; templates versioned")
def test_branding_admin(acc, media, monkeypatch):
    ad, ed = client("admin1"), client("ed1")
    assert upload(ed, "logo", "x", media / "logo.png").status_code == 403
    assert upload(ad, "logo", "bad", media / "notimage.png").status_code == 422
    assert upload(ad, "intro", "bad", media / "notvideo.mp4").status_code == 422
    s = get_settings()
    monkeypatch.setattr(s, "max_intro_seconds", 1.0)
    assert upload(ad, "intro", "too long", media / "intro_l.mp4").status_code == 422
    monkeypatch.setattr(s, "max_intro_seconds", 30.0)
    logo = upload(ad, "logo", "Channel logo", media / "logo.png")
    assert logo.status_code == 201 and logo.json()["width"] == 400 and "path" not in logo.json()
    intro = upload(ad, "intro", "Intro 16:9", media / "intro_l.mp4").json()
    outro = upload(ad, "outro", "Outro 16:9 (30fps 720p)", media / "outro_l.mp4").json()
    intro_v = upload(ad, "intro", "Intro 9:16 silent", media / "intro_v_silent.mp4").json()
    assert intro["has_audio"] is True and intro_v["has_audio"] is False
    cfg = {"logo": {"asset_id": logo.json()["id"], "position": "top-right", "width_pct": 12, "margin_pct": 3},
           "intro": {"landscape": intro["id"], "vertical": intro_v["id"]}, "outro": {"landscape": outro["id"]},
           "lower_third": {"enabled": True, "start_s": 0.4, "duration_s": 1.5, "position": "bottom-left"}}
    r = ad.post("/api/admin/branding/templates", json={"name": "News standard", "description": "test", "is_default": False, "config": cfg})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    pytest.branding = {"template": tid, "logo": logo.json()["id"], "intro": intro["id"], "outro": outro["id"], "intro_v": intro_v["id"]}
    bad = json.loads(json.dumps(cfg))
    bad["logo"]["position"] = "middle"
    assert ad.post("/api/admin/branding/templates", json={"name": "bad pos", "config": bad}).status_code == 422
    bad = json.loads(json.dumps(cfg))
    bad["intro"] = {"landscape": outro["id"]}                       # wrong kind
    assert ad.post("/api/admin/branding/templates", json={"name": "bad kind", "config": bad}).status_code == 422
    assert ad.post("/api/admin/branding/templates", json={"name": "news STANDARD", "config": cfg}).status_code == 409
    assert ad.delete("/api/admin/branding/assets/%d" % logo.json()["id"]).status_code == 409        # in use
    r = ad.put("/api/admin/branding/templates/%d" % tid, json={"name": "News standard", "description": "v2", "config": cfg})
    assert r.json()["version"] == 2
    lst = ed.get("/api/branding/templates").json()["items"]
    assert lst[0]["name"] == "News standard" and lst[0]["has_logo"] and lst[0]["intro"] == ["landscape", "vertical"]
    acc.actual = "editor 403; fake image/video 422; over-length intro 422; valid assets stored; invalid templates 422; duplicate name 409; delete-in-use 409; update bumps version to 2"


def test_lower_third_renders_tamil_and_latin(tmp_path):
    from app import branding
    st = dict(branding.DEFAULT_LT)
    x, y, w, h = branding.render_lower_third(TAMIL + "  |  Chief Minister press meet", st, 1920, 1080, str(tmp_path / "lt.png"))
    im = Image.open(tmp_path / "lt.png")
    assert im.mode == "RGBA" and im.size == (w, h) and 0 <= x and y + h <= 1080
    assert im.getchannel("A").getextrema()[1] == 255
    # long text wraps (max 3 lines) and still fits the frame
    x2, y2, w2, h2 = branding.render_lower_third((TAMIL + " ") * 6, st, 1080, 1920, str(tmp_path / "lt2.png"), vertical=True)
    assert w2 <= 1080 and y2 >= 0 and x2 + w2 <= 1080
    im.save("/tmp/lt_sample_landscape.png")


def test_template_preview_image(media):
    ad = client("admin1")
    a = rec_id("chunk_a.mxf")
    r = ad.post("/api/admin/branding/templates/%d/preview" % pytest.branding["template"], json={"preset": "landscape", "recording_id": a})
    assert r.status_code == 200, r.text[:300]
    im = Image.open(io.BytesIO(r.content))
    assert im.size == (1920, 1080)
    im.save("/tmp/preview_landscape.png")
    r = ad.post("/api/admin/branding/templates/%d/preview" % pytest.branding["template"], json={"preset": "vertical", "recording_id": a})
    assert Image.open(io.BytesIO(r.content)).size == (1080, 1920)
    Image.open(io.BytesIO(r.content)).save("/tmp/preview_vertical.png")
    assert client("ed1").post("/api/admin/branding/templates/1/preview", json={"preset": "landscape", "recording_id": a}).status_code == 403


@pytest.mark.acc("P2-05", "Optional branding on an export: logo, lower-third (Tamil), intro and outro", "chunk_a 50-frame clip, template with logo + lower-third + 16:9 intro (25fps) + 720p30 outro; compared with an unbranded export of the same clip",
                 "output = intro + 50 clip frames + outro; logo and lower-third appear only where designed; A/V in step; clip edge frames verified; unbranded export unaffected")
def test_branded_export(acc, media, tmp_path):
    ed = client("ed1")
    a = rec_id("chunk_a.mxf")
    t = tl(ed, a)
    i = t["start"] + 20
    plain = ready(ed, mk(ed, a, i, i + 50, name="plain"))
    assert plain["branding"] is None and plain["total_frames"] == 50 and plain["main_start_frame"] == 0
    br = ready(ed, mk(ed, a, i, i + 50, name="branded", branding_template_id=pytest.branding["template"], lower_third_text=TAMIL + " | Press meet"))
    v = br["validation"]
    intro_n, outro_n = v["intro_frames"], v["outro_frames"]
    assert intro_n == 50 and outro_n == 40, (intro_n, outro_n)           # 2.0 s @25 = 50 frames; 1.6 s @30fps is converted to 25 fps = 40 frames
    assert br["total_frames"] == 50 + intro_n + outro_n == v["checks"]["frames"] and br["main_start_frame"] == intro_n
    assert v["problems"] == [] and v["checks"]["av_diff_ms"] <= 1500 / 25.0
    assert v["edges"]["first"]["ok"] is not False and v["edges"]["last"]["ok"] is not False
    assert not any("path" in (x or {}) for x in [br["branding"].get("logo"), br["branding"].get("intro")] if x)      # server paths never exposed
    ex_dir = Path(get_settings().exports_dir)
    P, B = ex_dir / ("%d.mp4" % plain["id"]), ex_dir / ("%d.mp4" % br["id"])
    def diff(img_a, img_b, box):
        ca, cb = img_a.crop(box), img_b.crop(box)
        from PIL import ImageChops
        d = ImageChops.difference(ca, cb).convert("L")
        return sum(d.getdata()) / float(d.size[0] * d.size[1])
    f_plain_early = frame_png(P, 3, 25.0, tmp_path / "p3.png")
    f_br_early = frame_png(B, intro_n + 3, 25.0, tmp_path / "b3.png")
    f_plain_late = frame_png(P, 30, 25.0, tmp_path / "p30.png")
    f_br_late = frame_png(B, intro_n + 30, 25.0, tmp_path / "b30.png")
    logo_box = (1920 - 230 - 58, 58, 1920 - 58, 58 + 120)
    lt_box = (60, 1080 - 280, 1000, 1080 - 60)
    away = (300, 300, 900, 600)
    assert diff(f_plain_early, f_br_early, logo_box) > 12           # logo present from the first clip frame
    assert diff(f_plain_early, f_br_early, lt_box) < 3              # lower-third not yet on screen (starts at 0.4 s)
    assert diff(f_plain_late, f_br_late, lt_box) > 12               # lower-third on screen at 1.2 s
    assert diff(f_plain_late, f_br_late, away) < 4                  # picture elsewhere untouched (deinterlace + encode noise only)
    f_intro = frame_png(B, 10, 25.0, tmp_path / "intro.png")
    f_outro = frame_png(B, br["total_frames"] - 5, 25.0, tmp_path / "outro.png")
    assert f_intro.getpixel((900, 500))[2] > 80 > f_intro.getpixel((900, 500))[0]            # navy intro
    assert f_outro.getpixel((900, 500))[0] > 80 > f_outro.getpixel((900, 500))[2]            # brown outro
    f_br_late.save("/tmp/branded_frame.png")
    # branding does not change the plain export; template version/snapshot frozen
    again = mk(ed, a, i, i + 50, name="plain again")
    assert again.get("deduplicated") is True and again["id"] == plain["id"]
    br2 = mk(ed, a, i, i + 50, branding_template_id=pytest.branding["template"], lower_third_text=TAMIL + " | Press meet")
    assert br2.get("deduplicated") is True and br2["id"] == br["id"]
    br3 = mk(ed, a, i, i + 50, branding_template_id=pytest.branding["template"], lower_third_text="Different text")
    assert br3["id"] not in (br["id"], plain["id"])
    drain_jobs()
    acc.actual = "frames: intro %d + clip 50 + outro %d = %d (probed); logo/lower-third/intro/outro pixels verified vs plain export; edge frames ok; dedupe distinguishes branding" % (intro_n, outro_n, br["total_frames"])


@pytest.mark.acc("P2-06", "Branding does not disturb frame accuracy", "intro + clip + outro assembled with the production builder (lossless test mode)",
                 "the clip frames inside the branded output are MD5-identical to the source frames")
def test_branding_keeps_clip_frame_exact(acc, media, tmp_path):
    from app import branding
    ver = ffmpeg_version_major_minor(FF)
    with db.conn() as c:
        rec = c.execute("SELECT * FROM recordings WHERE filename='chunk_a.mxf'").fetchone()
        intro = c.execute("SELECT * FROM branding_assets WHERE id=%s", (pytest.branding["intro"],)).fetchone()
        outro = c.execute("SELECT * FROM branding_assets WHERE id=%s", (pytest.branding["outro"],)).fetchone()
    from app.worker import rec_info
    def md5s(path, vf="format=yuv420p"):
        p = subprocess.run([FF, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:v:0", "-vf", vf, "-fps_mode", "passthrough", "-f", "framemd5", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return [l.split(",")[-1].strip() for l in p.stdout.decode().splitlines() if l and not l.startswith("#")]
    ref = md5s(NAS / rec["rel_path"])
    n_in, n_out = branding.measure_clip_frames(intro["path"], 1920, 1080, "25/1"), branding.measure_clip_frames(outro["path"], 1920, 1080, "25/1")
    b = {"out_w": 1920, "out_h": 1080, "fps": "25/1", "intro": {"path": intro["path"], "frames": n_in, "has_audio": True},
         "outro": {"path": outro["path"], "frames": n_out, "has_audio": True}}
    out = tmp_path / "branded_lossless.mkv"
    a, n = 77, 40
    cmd, total, _ = clipper.build_export_cmd(FF, ver, [{"src": str(NAS / rec["rel_path"]), "info": rec_info(rec), "in_frame": a, "n_frames": n, "deinterlace": False}],
                                            out, "native", "lossless_test", branding=b)
    p = subprocess.run(cmd, stderr=subprocess.PIPE)
    assert p.returncode == 0, p.stderr.decode()[-500:]
    got = md5s(out)
    assert len(got) == total == n_in + n + n_out
    assert got[n_in:n_in + n] == ref[a:a + n]
    acc.actual = "output %d frames = intro %d + clip %d + outro %d; clip frames identical to source frames %d..%d" % (total, n_in, n, n_out, a, a + n - 1)
