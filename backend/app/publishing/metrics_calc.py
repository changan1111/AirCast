"""Performance numbers: pure helpers (no database, no network) so they can be tested on their own.

* when to read a post's numbers again (a few readings in the first hours, then fewer, up to day 30);
* turning each platform's answer into one common shape: views, likes, comments, shares, saves, reach.

"Views" mean what each platform means by it: YouTube views, Instagram/Facebook reel plays, X impressions.
"""
from datetime import timedelta

FIELDS = ("views", "likes", "comments", "shares", "saves", "reach")
DEFAULT_CHECKPOINTS = (1, 6, 24, 72, 168, 336, 720)


def parse_checkpoints(text, default=DEFAULT_CHECKPOINTS):
    out = []
    for part in str(text or "").split(","):
        try:
            h = float(part.strip())
        except ValueError:
            continue
        if h > 0:
            out.append(h)
    return sorted(set(out)) or list(default)


def first_due(published_at, checkpoints):
    return published_at + timedelta(hours=checkpoints[0])


def next_due(published_at, now, checkpoints):
    """The first reading time that is still ahead of `now`; None when every checkpoint has passed (we are done)."""
    for h in checkpoints:
        t = published_at + timedelta(hours=h)
        if t > now:
            return t
    return None


def engagement(m):
    return sum((m.get(k) or 0) for k in ("likes", "comments", "shares", "saves"))


def engagement_rate(m):
    """Engagement as a percentage of views; None when there are no views to compare with."""
    v = m.get("views") or 0
    return round(engagement(m) * 100.0 / v, 2) if v > 0 else None


def _int(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _blank():
    return {k: None for k in FIELDS}


def _first(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def from_youtube(item):
    st = (item or {}).get("statistics") or {}
    m = _blank()
    m.update(views=_int(st.get("viewCount")), likes=_int(st.get("likeCount")), comments=_int(st.get("commentCount")))
    return m


def insights_values(payload):
    """Graph 'insights' answer -> {metric name: number}. Understands values[] and total_value, and sums reaction breakdowns."""
    out = {}
    for d in (payload or {}).get("data") or []:
        name, val = d.get("name"), None
        if d.get("values"):
            val = d["values"][0].get("value")
        elif isinstance(d.get("total_value"), dict):
            val = d["total_value"].get("value")
        if isinstance(val, dict):
            val = sum(_int(x) or 0 for x in val.values())
        n = _int(val)
        if name and n is not None:
            out[name] = n
    return out


def from_instagram(insights, fields):
    """insights: {metric: number}; fields: the media object's like_count / comments_count (work without the analytics permission)."""
    fields = fields or {}
    m = _blank()
    m.update(views=insights.get("views"), reach=insights.get("reach"), shares=insights.get("shares"), saves=insights.get("saved"),
             likes=_first(insights.get("likes"), _int(fields.get("like_count"))),
             comments=_first(insights.get("comments"), _int(fields.get("comments_count"))))
    return m


def summary_total(edge):
    return _int(((edge or {}).get("summary") or {}).get("total_count"))


def from_facebook(insights, views_names, edges):
    """insights: {metric: number}; edges: the video object with likes/comments summaries (need only pages_read_engagement)."""
    edges = edges or {}
    m = _blank()
    m.update(views=_first(*[insights.get(n) for n in views_names]),
             likes=_first(summary_total(edges.get("likes")), insights.get("post_video_likes_by_reaction_type")),
             comments=summary_total(edges.get("comments")))
    return m


def from_x(tweet):
    pm = (tweet or {}).get("public_metrics") or {}
    m = _blank()
    rt, q = _int(pm.get("retweet_count")), _int(pm.get("quote_count"))
    m.update(views=_first(_int(pm.get("impression_count")), _int(pm.get("view_count"))), likes=_int(pm.get("like_count")),
             comments=_int(pm.get("reply_count")), saves=_int(pm.get("bookmark_count")),
             shares=None if rt is None and q is None else (rt or 0) + (q or 0))
    return m
