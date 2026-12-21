"""Metrics tab: index and preview timings per recording (search by file name), a summary for the chosen period, and a CSV for a spreadsheet."""
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from .. import db, security
from .. import services_metrics as M

router = APIRouter(prefix="/api/metrics", tags=["metrics"])

VIEWS = "^(all|problems|no_preview|running)$"


@router.get("")
def metrics_list(q: str = Query("", max_length=200), days: int = Query(7, ge=0, le=365), view: str = Query("all", pattern=VIEWS),
                 page: int = Query(0, ge=0), per: int = Query(50, ge=1, le=200), user=Depends(security.require_user)):
    """One row per recording: original size, index start/end, preview queue wait, start/end, took, size. days=0 means everything kept."""
    with db.conn() as c:
        total, items = M.list_rows(c, q=q, days=days, view=view, limit=per, offset=page * per)
    return {"total": total, "page": page, "per": per, "items": items}


@router.get("/summary")
def metrics_summary(days: int = Query(7, ge=1, le=365), user=Depends(security.require_user)):
    """Totals, per-day figures and speed per build method for the last N days."""
    with db.conn() as c:
        return M.summary(c, days)


@router.get("/export.csv")
def metrics_csv(q: str = Query("", max_length=200), days: int = Query(7, ge=0, le=365), view: str = Query("all", pattern=VIEWS),
                user=Depends(security.require_user)):
    """The same rows as the table (all pages, up to 20 000) as a CSV file, times in ISO format."""
    with db.conn() as c:
        _, items = M.list_rows(c, q=q, days=days, view=view, limit=20000, offset=0)
    return Response(M.csv_text(items), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="aircast-metrics.csv"'})
