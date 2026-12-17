import json
import os
import subprocess
import tempfile
from fractions import Fraction
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import audit, branding, db, security
from ..config import get_settings
from ..media import clipper
from ..media.ffrun import ffmpeg_version_major_minor
from ..worker import rec_info
from .exports import save_upload

router = APIRouter(prefix="/api/branding", tags=["branding"])
admin_router = APIRouter(prefix="/api/admin/branding", tags=["branding-admin"])


def _template_public(t):
    cfg = t["config"]
    return {"id": t["id"], "name": t["name"], "description": t["description"], "is_default": t["is_default"],
            "has_logo": bool(cfg.get("logo")), "intro": sorted((cfg.get("intro") or {}).keys()),
            "outro": sorted((cfg.get("outro") or {}).keys()),
            "lower_third": bool((cfg.get("lower_third") or {}).get("enabled", False)), "version": t["version"]}


@router.get("/templates")
def list_templates(user=Depends(security.require_user)):
    """Templates an editor may choose. Branding is optional: choosing none is always allowed."""
    with db.conn() as c:
        rows = c.execute("SELECT * FROM branding_templates WHERE active ORDER BY is_default DESC, name").fetchall()
    return {"items": [_template_public(r) for r in rows]}


# ------------------------------------------------------------------------------------------ assets (admin)
def _asset_out(a):
    a = dict(a)
    a.pop("path", None)
    return a


@admin_router.get("/assets")
def list_assets(user=Depends(security.require_admin)):
    with db.conn() as c:
        rows = c.execute("SELECT * FROM branding_assets WHERE deleted_at IS NULL ORDER BY kind, name").fetchall()
    return {"items": [_asset_out(r) for r in rows]}


@admin_router.post("/assets", status_code=201)
async def upload_asset(request: Request, kind: str = Form(...), name: str = Form(...), file: UploadFile = File(...),
                       user=Depends(security.require_admin)):
    s = get_settings()
    s.ensure_dirs()
    if kind not in ("logo", "intro", "outro"):
        raise HTTPException(422, "kind must be logo, intro or outro")
    name = name.strip()[:100]
    if not name:
        raise HTTPException(422, "name is required")
    limit = (s.max_logo_mb if kind == "logo" else s.max_asset_mb) * 1024 * 1024
    tmp = await save_upload(file, limit)
    try:
        try:
            if kind == "logo":
                final_tmp = tmp + ".png"
                w, h = branding.process_logo(tmp, final_tmp)
                os.replace(final_tmp, tmp)
                meta = {"width": w, "height": h, "duration_s": None, "has_audio": None}
                ext = "png"
            else:
                meta = branding.inspect_video(tmp)
                ext = "mp4" if (file.filename or "").lower().endswith(".mp4") else "mov" if (file.filename or "").lower().endswith(".mov") else "bin"
        except branding.BrandingError as e:
            raise HTTPException(422, str(e))
        sha = branding.sha256_file(tmp)
        dest = s.branding_dir / "assets" / ("%s.%s" % (sha[:32], ext))
        os.replace(tmp, str(dest))
        tmp = None
        with db.conn() as c:
            a = c.execute("INSERT INTO branding_assets(kind, name, filename, path, sha256, size_bytes, width, height, duration_s, has_audio, uploaded_by) "
                          "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                          (kind, name, (file.filename or "upload")[:200], str(dest), sha, os.path.getsize(dest), meta["width"], meta["height"],
                           meta["duration_s"], meta["has_audio"], user["id"])).fetchone()
            audit.log(c, "branding.asset_uploaded", user=user, target_type="branding_asset", target_id=a["id"], ip=security.client_ip(request),
                      detail={"kind": kind, "name": name, "sha256": sha[:16], "size": a["size_bytes"]})
        return _asset_out(a)
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


@admin_router.get("/assets/{aid}/file")
def asset_file(aid: int, user=Depends(security.require_admin)):
    with db.conn() as c:
        a = c.execute("SELECT * FROM branding_assets WHERE id=%s AND deleted_at IS NULL", (aid,)).fetchone()
    if not a or not os.path.exists(a["path"]):
        raise HTTPException(404, "asset not found")
    return FileResponse(a["path"], media_type="image/png" if a["kind"] == "logo" else "video/mp4")


@admin_router.delete("/assets/{aid}")
def delete_asset(aid: int, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        a = c.execute("SELECT * FROM branding_assets WHERE id=%s AND deleted_at IS NULL FOR UPDATE", (aid,)).fetchone()
        if not a:
            raise HTTPException(404, "asset not found")
        used = c.execute("SELECT name FROM branding_templates WHERE active AND config::text ~ %s",
                         (r'("asset_id": %d[,}])|(: %d[,}])' % (aid, aid),)).fetchall()
        if used:
            raise HTTPException(409, "asset is used by template(s): " + ", ".join(u["name"] for u in used))
        c.execute("UPDATE branding_assets SET deleted_at=now() WHERE id=%s", (aid,))
        audit.log(c, "branding.asset_deleted", user=user, target_type="branding_asset", target_id=aid, ip=security.client_ip(request))
    return {"ok": True}


# ------------------------------------------------------------------------------------------ templates (admin)
class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    is_default: bool = False
    config: dict


def _validated(c, cfg):
    assets = {a["id"]: a for a in c.execute("SELECT * FROM branding_assets WHERE deleted_at IS NULL").fetchall()}
    try:
        return branding.validate_config(cfg, assets)
    except (branding.BrandingError, ValueError, TypeError) as e:
        raise HTTPException(422, "invalid template: %s" % e)


@admin_router.get("/templates")
def admin_templates(user=Depends(security.require_admin)):
    with db.conn() as c:
        rows = c.execute("SELECT * FROM branding_templates WHERE active ORDER BY name").fetchall()
    return {"items": rows}


@admin_router.post("/templates", status_code=201)
def create_template(body: TemplateIn, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        cfg = _validated(c, body.config)
        if c.execute("SELECT 1 FROM branding_templates WHERE active AND lower(name)=lower(%s)", (body.name,)).fetchone():
            raise HTTPException(409, "a template with this name already exists")
        if body.is_default:
            c.execute("UPDATE branding_templates SET is_default=false")
        t = c.execute("INSERT INTO branding_templates(name, description, is_default, config, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING *",
                      (body.name, body.description, body.is_default, json.dumps(cfg), user["id"])).fetchone()
        audit.log(c, "branding.template_created", user=user, target_type="branding_template", target_id=t["id"], ip=security.client_ip(request),
                  detail={"name": body.name})
    return t


@admin_router.put("/templates/{tid}")
def update_template(tid: int, body: TemplateIn, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        old = c.execute("SELECT * FROM branding_templates WHERE id=%s AND active FOR UPDATE", (tid,)).fetchone()
        if not old:
            raise HTTPException(404, "template not found")
        cfg = _validated(c, body.config)
        if c.execute("SELECT 1 FROM branding_templates WHERE active AND lower(name)=lower(%s) AND id<>%s", (body.name, tid)).fetchone():
            raise HTTPException(409, "a template with this name already exists")
        if body.is_default:
            c.execute("UPDATE branding_templates SET is_default=false")
        t = c.execute("UPDATE branding_templates SET name=%s, description=%s, is_default=%s, config=%s, version=version+1, updated_at=now() "
                      "WHERE id=%s RETURNING *", (body.name, body.description, body.is_default, json.dumps(cfg), tid)).fetchone()
        audit.log(c, "branding.template_updated", user=user, target_type="branding_template", target_id=tid, ip=security.client_ip(request),
                  detail={"version": t["version"]})
    return t


@admin_router.delete("/templates/{tid}")
def delete_template(tid: int, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        r = c.execute("UPDATE branding_templates SET active=false, is_default=false WHERE id=%s AND active RETURNING id", (tid,)).fetchone()
        if not r:
            raise HTTPException(404, "template not found")
        audit.log(c, "branding.template_deleted", user=user, target_type="branding_template", target_id=tid, ip=security.client_ip(request))
    return {"ok": True}


class PreviewIn(BaseModel):
    preset: str = Field(pattern="^(landscape|vertical|square)$")
    recording_id: int
    text: Optional[str] = Field(default="முதலமைச்சர் செய்தியாளர் சந்திப்பு  |  Chief Minister press meet", max_length=160)
    pos: float = Field(default=0.5, ge=0, le=1, description="scrub position, 0 = start of recording, 1 = end")


@admin_router.post("/templates/{tid}/preview")
def preview_template(tid: int, body: PreviewIn, user=Depends(security.require_admin)):
    """One rendered frame (logo + lower-third) so the design can be judged before editors use it. Intro/outro are not rendered."""
    s = get_settings()
    s.ensure_dirs()
    with db.conn() as c:
        t = c.execute("SELECT * FROM branding_templates WHERE id=%s AND active", (tid,)).fetchone()
        if not t:
            raise HTTPException(404, "template not found")
        rec = c.execute("SELECT * FROM recordings WHERE id=%s AND state='COMPLETE'", (body.recording_id,)).fetchone()
        if not rec:
            raise HTTPException(404, "recording not found or not complete")
        try:
            snap = branding.resolve(c, t, body.preset, body.text)
        except branding.BrandingError as e:
            raise HTTPException(422, str(e))
    W, H = {"landscape": (1920, 1080), "vertical": (1080, 1920), "square": (1080, 1080)}[body.preset]
    fps = Fraction(rec["fps_num"], rec["fps_den"])
    fd, lt_png = tempfile.mkstemp(suffix=".png", dir=str(s.tmp_dir))
    os.close(fd)
    fd, out_png = tempfile.mkstemp(suffix=".png", dir=str(s.tmp_dir))
    os.close(fd)
    try:
        bd = {"out_w": W, "out_h": H, "fps": str(fps)}
        if snap and snap.get("logo"):
            bd["logo"] = snap["logo"]
        if snap and snap.get("lower_third"):
            lt = snap["lower_third"]
            x, y, _, _ = branding.render_lower_third(lt["text"], lt, W, H, lt_png, vertical=(body.preset == "vertical"))
            bd["lower_third"] = {"png": lt_png, "x": x, "y": y, "start_s": 0, "duration_s": 5, "static": True}
        frame = max(0, min((rec["n_frames"] or 100) - 1, round(body.pos * ((rec["n_frames"] or 100) - 1))))
        seg = {"src": str(s.nas_root / rec["rel_path"]), "info": rec_info(rec), "in_frame": frame, "n_frames": 1}
        cmd, _, _ = clipper.build_export_cmd(s.ffmpeg, ffmpeg_version_major_minor(s.ffmpeg), [seg], out_png, body.preset, "png_frame",
                                             0.5, s.seek_mode, s.audio_mode, branding=bd or None)
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        if p.returncode != 0 or os.path.getsize(out_png) == 0:
            raise HTTPException(500, "preview render failed: " + p.stderr.decode("utf-8", "replace")[-300:])
        return Response(content=open(out_png, "rb").read(), media_type="image/png", headers={"Cache-Control": "no-store"})
    except branding.BrandingError as e:
        raise HTTPException(422, str(e))
    finally:
        for f in (lt_png, out_png):
            try:
                os.remove(f)
            except OSError:
                pass
