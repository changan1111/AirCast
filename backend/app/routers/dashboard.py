"""Home dashboard: four numbers and short lists, each tied to the page where the work is done."""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException

from .. import db, security
from .analytics import TITLE
from .exports import ALERT

router = APIRouter(prefix="/api", tags=["dashboard"])
SHOW = 5


@router.get("/dashboard")
def dashboard(day_start: datetime, day_end: datetime, user=Depends(security.require_user)):
    """`day_start` / `day_end` are the person's own today (with time zone), so "today" means today where they sit."""
    if day_start.tzinfo is None or day_end.tzinfo is None:
        raise HTTPException(422, "day_start and day_end must include a time zone")
    if not timedelta(hours=1) <= day_end - day_start <= timedelta(hours=48):
        raise HTTPException(422, "choose a range of one day")
    admin = security.has_role(user, "admin")
    approver = security.has_role(user, "admin", "approver")
    editor = security.has_role(user, "editor")
    with db.conn() as c:
        # --- recordings made today
        rec = c.execute("SELECT count(*) FILTER (WHERE state='COMPLETE') AS ready, count(*) FILTER (WHERE state='UNSTABLE') AS recording_now, count(*) AS total "
                        "FROM recordings WHERE recorded_at >= %s AND recorded_at < %s", (day_start, day_end)).fetchone()
        latest = c.execute("SELECT id, filename, recorded_at, state, duration_s FROM recordings WHERE recorded_at >= %s AND recorded_at < %s "
                           "AND state IN ('COMPLETE','UNSTABLE') ORDER BY recorded_at DESC LIMIT %s", (day_start, day_end, SHOW)).fetchall()

        # --- clips waiting for review. Approvers see everybody's; an editor sees their own clips that wait for someone.
        if approver:
            waiting = c.execute("SELECT count(*) AS n FROM exports e WHERE e.state='ready' AND e.review_state='submitted'").fetchone()["n"]
            rows = c.execute("SELECT e.id, COALESCE(NULLIF(e.title,''), NULLIF(e.name,''), 'Export #' || e.id) AS title, e.submitted_at, su.display_name AS by "
                             "FROM exports e LEFT JOIN users su ON su.id=e.submitted_by WHERE e.state='ready' AND e.review_state='submitted' "
                             "ORDER BY e.submitted_at LIMIT %s", (SHOW,)).fetchall()
            rejected = 0
        else:
            waiting = c.execute("SELECT count(*) AS n FROM exports e WHERE e.state='ready' AND e.review_state='submitted' AND e.created_by=%s", (user["id"],)).fetchone()["n"]
            rows = c.execute("SELECT e.id, COALESCE(NULLIF(e.title,''), NULLIF(e.name,''), 'Export #' || e.id) AS title, e.submitted_at, su.display_name AS by "
                             "FROM exports e LEFT JOIN users su ON su.id=e.submitted_by WHERE e.state='ready' AND e.review_state='submitted' AND e.created_by=%s "
                             "ORDER BY e.submitted_at LIMIT %s", (user["id"], SHOW)).fetchall()
            rejected = 0
        if editor or admin:
            rejected = c.execute("SELECT count(*) AS n FROM exports e WHERE e.created_by=%s AND e.state='ready' AND e.review_state='rejected' "
                                 "AND (e.alert_ack_at IS NULL OR e.alert_ack_at < COALESCE(e.reviewed_at, e.created_at))", (user["id"],)).fetchone()["n"]

        # --- posts that go out today (still waiting for their time), and how many already went out
        sched = c.execute("SELECT count(*) AS n FROM publications p WHERE p.state='queued' AND p.scheduled_at >= %s AND p.scheduled_at < %s", (day_start, day_end)).fetchone()["n"]
        posted = c.execute("SELECT count(*) AS n FROM publications p WHERE p.state='published' AND p.mode='live' AND p.finished_at >= %s AND p.finished_at < %s", (day_start, day_end)).fetchone()["n"]
        next_posts = c.execute("SELECT p.id, p.export_id, p.platform, p.scheduled_at, a.label AS account_label, " + TITLE + " AS title "
                               "FROM publications p JOIN exports e ON e.id=p.export_id JOIN platform_accounts a ON a.id=p.account_id "
                               "WHERE p.state='queued' AND p.scheduled_at >= %s AND p.scheduled_at < %s ORDER BY p.scheduled_at LIMIT %s",
                               (day_start, day_end, SHOW)).fetchall()

        # --- failures: failed exports (everybody's for an administrator, the person's own for an editor) and failed posts (administrator, approver)
        ex_where = "e.state='failed' AND " + ALERT
        ex_args: list = []
        if not admin:
            ex_where += " AND e.created_by=%s"
            ex_args.append(user["id"])
        show_exports = admin or editor
        ex_n, ex_items = 0, []
        if show_exports:
            ex_n = c.execute("SELECT count(*) AS n FROM exports e WHERE " + ex_where, ex_args).fetchone()["n"]
            ex_items = c.execute("SELECT e.id, COALESCE(NULLIF(e.title,''), NULLIF(e.name,''), 'Export #' || e.id) AS title, e.error, COALESCE(e.finished_at, e.created_at) AS at "
                                 "FROM exports e WHERE " + ex_where + " ORDER BY at DESC LIMIT %s", ex_args + [SHOW]).fetchall()
        po_n, po_items = 0, []
        if approver:
            po_where = "p.state IN ('failed','needs_attention') AND COALESCE(p.finished_at, p.created_at) > now() - interval '14 days'"
            po_n = c.execute("SELECT count(*) AS n FROM publications p WHERE " + po_where).fetchone()["n"]
            po_items = c.execute("SELECT p.id, p.export_id, p.platform, p.state, p.last_error, COALESCE(p.finished_at, p.created_at) AS at, " + TITLE + " AS title "
                                 "FROM publications p JOIN exports e ON e.id=p.export_id WHERE " + po_where + " ORDER BY at DESC LIMIT %s", (SHOW,)).fetchall()
    return {
        "recordings": {"today": rec["total"], "ready": rec["ready"], "recording_now": rec["recording_now"], "latest": latest},
        "review": {"waiting": waiting, "rejected": rejected, "scope": "all" if approver else "mine", "items": rows},
        "scheduled": {"today": sched, "posted_today": posted, "items": next_posts},
        "failures": {"total": ex_n + po_n, "exports": ex_n, "posts": po_n, "export_items": ex_items, "post_items": po_items},
    }
