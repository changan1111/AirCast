"""Saved title / description templates (hashtags, channel sign-off lines). Anyone signed in can use and add them;
a template can be changed or deleted by the person who made it or by an administrator."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .. import audit, db, security

router = APIRouter(prefix="/api/templates", tags=["templates"])

Platform = Literal["any", "youtube", "facebook", "instagram", "x"]
Kind = Literal["title", "description"]
MAX_TEMPLATES = 500
TITLE_MAX = 300


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    platform: Platform = "any"
    kind: Kind = "description"
    body: str = Field(min_length=1, max_length=5000)

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        v = v.strip()
        if not v:
            raise ValueError("give the template a name")
        return v

    @field_validator("body")
    @classmethod
    def _body(cls, v):
        v = v.strip("\r\n \t")
        if not v:
            raise ValueError("the template text is empty")
        return v

    @model_validator(mode="after")
    def _title_len(self):
        if self.kind == "title" and len(self.body) > TITLE_MAX:
            raise ValueError("a title template can be at most %d characters" % TITLE_MAX)
        return self


class TemplatePatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    platform: Optional[Platform] = None
    kind: Optional[Kind] = None
    body: Optional[str] = Field(default=None, min_length=1, max_length=5000)


SELECT = "SELECT t.id, t.name, t.platform, t.kind, t.body, t.created_by, u.display_name AS created_by_name, t.updated_at FROM text_templates t LEFT JOIN users u ON u.id=t.created_by "


def _out(r, user):
    r = dict(r)
    r["can_edit"] = security.has_role(user, "admin") or r["created_by"] == user["id"]
    return r


def _get(c, tid, user, need_edit=False):
    r = c.execute(SELECT + "WHERE t.id=%s", (tid,)).fetchone()
    if not r:
        raise HTTPException(404, "template not found")
    if need_edit and not (security.has_role(user, "admin") or r["created_by"] == user["id"]):
        raise HTTPException(403, "only the person who made this template or an administrator can change it")
    return r


@router.get("")
def list_templates(platform: Optional[str] = None, kind: Optional[str] = None, user=Depends(security.require_user)):
    where, args = [], []
    if platform:
        where.append("t.platform IN ('any', %s)")
        args.append(platform)
    if kind:
        where.append("t.kind=%s")
        args.append(kind)
    w = ("WHERE " + " AND ".join(where) + " ") if where else ""
    with db.conn() as c:
        rows = c.execute(SELECT + w + "ORDER BY t.platform, t.kind, lower(t.name), t.id", args).fetchall()
    return {"items": [_out(r, user) for r in rows]}


@router.post("", status_code=201)
def create_template(body: TemplateIn, request: Request, user=Depends(security.require_user)):
    with db.conn() as c:
        if c.execute("SELECT count(*) AS n FROM text_templates").fetchone()["n"] >= MAX_TEMPLATES:
            raise HTTPException(409, "there are already %d templates; delete some first" % MAX_TEMPLATES)
        tid = c.execute("INSERT INTO text_templates(name, platform, kind, body, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                        (body.name, body.platform, body.kind, body.body, user["id"])).fetchone()["id"]
        audit.log(c, "template.created", user=user, target_type="template", target_id=tid, ip=security.client_ip(request),
                  detail={"name": body.name, "platform": body.platform, "kind": body.kind})
        return _out(_get(c, tid, user), user)


@router.patch("/{tid}")
def update_template(tid: int, body: TemplatePatch, request: Request, user=Depends(security.require_user)):
    with db.conn() as c:
        cur = _get(c, tid, user, need_edit=True)
        try:
            merged = TemplateIn(name=body.name if body.name is not None else cur["name"], platform=body.platform or cur["platform"],
                                kind=body.kind or cur["kind"], body=body.body if body.body is not None else cur["body"])     # re-checks every rule
        except ValidationError as e:
            raise HTTPException(422, "; ".join(x["msg"].replace("Value error, ", "") for x in e.errors()))
        c.execute("UPDATE text_templates SET name=%s, platform=%s, kind=%s, body=%s, updated_at=now() WHERE id=%s",
                  (merged.name, merged.platform, merged.kind, merged.body, tid))
        audit.log(c, "template.updated", user=user, target_type="template", target_id=tid, ip=security.client_ip(request))
        return _out(_get(c, tid, user), user)


@router.delete("/{tid}")
def delete_template(tid: int, request: Request, user=Depends(security.require_user)):
    with db.conn() as c:
        cur = _get(c, tid, user, need_edit=True)
        c.execute("DELETE FROM text_templates WHERE id=%s", (tid,))
        audit.log(c, "template.deleted", user=user, target_type="template", target_id=tid, ip=security.client_ip(request), detail={"name": cur["name"]})
    return {"result": "deleted"}
