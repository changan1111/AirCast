from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import db, license as L, security

router = APIRouter(prefix="/api", tags=["licence"])


class LicenceIn(BaseModel):
    licence: str = Field(min_length=20, max_length=20000)


@router.get("/license")
def licence_summary(user=Depends(security.require_user)):
    """For the banner every signed-in user sees."""
    with db.conn() as c:
        return L.public(L.current(c))


@router.get("/admin/license")
def licence_detail(user=Depends(security.require_admin)):
    with db.conn() as c:
        st = L.current(c)
        st["users_active"] = c.execute("SELECT count(*) AS n FROM users WHERE is_active").fetchone()["n"]
    return st


@router.put("/admin/license")
def install_licence(body: LicenceIn, request: Request, user=Depends(security.require_admin)):
    with db.conn() as c:
        st = L.install(c, body.licence, user, security.client_ip(request))
        st["users_active"] = c.execute("SELECT count(*) AS n FROM users WHERE is_active").fetchone()["n"]
    return st
