from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import audit, db, security
from .. import services_jobs as jobs

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("/proxy-activity")
def proxy_activity(user=Depends(security.require_user)):
    """Which previews are being made now and which finished, read from the activity log (data/logs/proxy_activity.log)."""
    from .. import activity_log
    from ..config import get_settings
    return activity_log.status(get_settings().activity_log)


@router.get("")
def list_jobs(state: Optional[str] = None, type: Optional[str] = None, limit: int = Query(100, ge=1, le=500),
              user=Depends(security.require_user)):
    where, args = [], []
    if not security.has_role(user, "admin"):
        where.append("created_by=%s")
        args.append(user["id"])
    if state:
        where.append("state=%s")
        args.append(state)
    if type:
        where.append("type=%s")
        args.append(type)
    w = ("WHERE " + " AND ".join(where)) if where else ""
    with db.conn() as c:
        rows = c.execute("SELECT id, type, state, priority, progress, attempts, max_attempts, error, created_by, created_at, "
                         "started_at, finished_at, payload, run_after, locked_by FROM jobs " + w + " ORDER BY id DESC LIMIT %s",
                         args + [limit]).fetchall()
    return {"items": rows}


def _guard(c, job_id, user):
    j = c.execute("SELECT created_by FROM jobs WHERE id=%s", (job_id,)).fetchone()
    if not j:
        raise HTTPException(404, "job not found")
    if not security.has_role(user, "admin") and j["created_by"] != user["id"]:
        raise HTTPException(403, "only the creator or an administrator can do this")


@router.post("/{jid}/cancel")
def cancel(jid: int, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        _guard(c, jid, user)
        res = jobs.cancel(c, jid)
        audit.log(c, "job.cancel", user=user, target_type="job", target_id=jid, ip=security.client_ip(request), detail={"result": res})
    return {"result": res}


@router.post("/{jid}/retry")
def retry(jid: int, request: Request, user=Depends(security.require_editor)):
    with db.conn() as c:
        _guard(c, jid, user)
        if not jobs.retry(c, jid):
            raise HTTPException(409, "only failed or cancelled jobs can be retried")
        audit.log(c, "job.retry", user=user, target_type="job", target_id=jid, ip=security.client_ip(request))
    return {"result": "queued"}
