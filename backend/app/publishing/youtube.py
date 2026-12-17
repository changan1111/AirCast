"""YouTube Data API v3: resumable upload (videos.insert) + optional custom thumbnail.

Verified against the official docs/revision history on 2026-12-11 (see docs/PUBLISHING.md):
* privacyStatus is ALWAYS sent (YouTube defaults to public when omitted since 2 Nov 2026);
* selfDeclaredMadeForKids and paidProductPlacementDetails are sent explicitly;
* uploads are resumable: the session URI is saved, so a retry asks the server how much arrived and continues;
  if the last chunk was received but the response was lost, the status query returns the finished video (no duplicate).
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from .base import Adapter, Issue, Result, json_of, read_chunks, request
from .errors import Invalid, QuotaExceeded, Rejected, Transient

UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMB = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
CHANNELS = "https://www.googleapis.com/youtube/v3/channels"


def _quota_hint(sc, text):
    t = text.lower()
    return sc == 403 and ("quotaexceeded" in t or "uploadlimitexceeded" in t or "dailylimitexceeded" in t or "quota" in t)


def seconds_to_pacific_midnight():
    la = ZoneInfo("America/Los_Angeles")
    n = datetime.now(la)
    nxt = (n + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)
    return max(60.0, (nxt - n).total_seconds())


def _raw(ctx, method, url, **kw):
    """Upload-session calls (no auth header): map network failures to Transient so the saved session is resumed."""
    try:
        return ctx.http.request(method, url, **kw)
    except (httpx.TimeoutException, httpx.TransportError) as e:
        raise Transient("network error: %s" % type(e).__name__)


def total_seconds(ex):
    return float(ex["total_frames"] or ex["n_frames"]) * ex["fps_den"] / ex["fps_num"]


class YouTube(Adapter):
    platform = "youtube"

    def preflight(self, ex, cfg):
        out = []
        title = (ex.get("title") or "").strip()
        if not title:
            out.append(Issue("error", "title_required", "A title is required for YouTube."))
        if len(title) > cfg["title_max"]:
            out.append(Issue("error", "title_too_long", "Title is %d characters; YouTube allows %d." % (len(title), cfg["title_max"])))
        if "<" in title or ">" in title:
            out.append(Issue("error", "title_chars", "YouTube titles cannot contain < or >."))
        if len((ex.get("description") or "").encode()) > cfg["description_max_bytes"]:
            out.append(Issue("error", "description_too_long", "Description exceeds %d bytes." % cfg["description_max_bytes"]))
        if (ex.get("output_size") or 0) > cfg["max_file_gb"] * 1024 ** 3:
            out.append(Issue("error", "file_too_large", "File exceeds %d GB." % cfg["max_file_gb"]))
        dur = total_seconds(ex)
        if ex["preset"] in ("vertical", "square") and dur > cfg["shorts_max_seconds"]:
            out.append(Issue("warn", "not_a_short", "Vertical but longer than %d s: YouTube will treat it as a normal video, not a Short." % cfg["shorts_max_seconds"]))
        if cfg["privacy"] == "public":
            out.append(Issue("warn", "goes_public", "Privacy is PUBLIC: the video is visible to everyone as soon as it is uploaded."))
        return out

    def build_metadata(self, ex, cfg, overrides):
        o = overrides or {}
        return {"title": (o.get("title") or ex.get("title") or "").strip(), "description": (o.get("description") if o.get("description") is not None else (ex.get("description") or "")),
                "privacy": o.get("privacy") or cfg["privacy"], "category_id": cfg["category_id"], "made_for_kids": bool(cfg["made_for_kids"]),
                "contains_synthetic_media": bool(cfg["contains_synthetic_media"]), "has_paid_product_placement": bool(cfg["has_paid_product_placement"]),
                "notify_subscribers": bool(cfg["notify_subscribers"]), "default_language": cfg.get("default_language") or ""}

    def test_connection(self, ctx):
        r = request(ctx, "GET", CHANNELS, params={"part": "snippet", "mine": "true"}, headers={"Authorization": "Bearer " + ctx.tokens.access()}, quota_hint=_quota_hint)
        items = json_of(r).get("items") or []
        if not items:
            raise Invalid("this Google account has no YouTube channel")
        return {"external_id": items[0]["id"], "name": items[0]["snippet"]["title"]}

    # ------------------------------------------------------------------------------------------
    def _status(self, ctx, session, total):
        """Ask the server what it has. Returns (offset, resource_or_None)."""
        r = _raw(ctx, "PUT", session, headers={"Content-Length": "0", "Content-Range": "bytes */%d" % total})
        if r.status_code in (200, 201):
            return total, json_of(r)
        if r.status_code == 308:
            rng = r.headers.get("range", "")
            return (int(rng.split("-")[-1]) + 1 if rng.startswith("bytes=") else 0), None
        if r.status_code in (404, 410):
            return None, None
        if r.status_code >= 500:
            raise Transient("status query failed (%d)" % r.status_code)
        raise Rejected("status query rejected (%d)" % r.status_code)

    def publish(self, ctx):
        st, m, total = ctx.state, ctx.meta, __import__("os").path.getsize(ctx.file_path)
        video_id = st.get("video_id")
        if not video_id:
            session = st.get("session_uri")
            resource, offset = None, 0
            if session:
                offset, resource = self._status(ctx, session, total)
                if offset is None:                         # session expired: nothing usable on the server
                    session, offset = None, 0
                    ctx.save("session_uri", None)
            if not session:
                body = {"snippet": {"title": m["title"], "description": m["description"], "categoryId": m["category_id"]},
                        "status": {"privacyStatus": m["privacy"], "selfDeclaredMadeForKids": m["made_for_kids"],
                                   "containsSyntheticMedia": m["contains_synthetic_media"]},
                        "paidProductPlacementDetails": {"hasPaidProductPlacement": m["has_paid_product_placement"]}}
                if m["default_language"]:
                    body["snippet"]["defaultLanguage"] = m["default_language"]
                    body["snippet"]["defaultAudioLanguage"] = m["default_language"]
                r = request(ctx, "POST", UPLOAD, quota_hint=_quota_hint, params={"uploadType": "resumable", "part": "snippet,status,paidProductPlacementDetails",
                                                                                 "notifySubscribers": str(m["notify_subscribers"]).lower()},
                            headers={"Authorization": "Bearer " + ctx.tokens.access(), "X-Upload-Content-Length": str(total), "X-Upload-Content-Type": "video/mp4"}, json=body)
                session = r.headers.get("location")
                if not session:
                    raise Transient("YouTube did not return an upload session")
                ctx.save("session_uri", session)
                ctx.save("offset", 0)
                offset = 0
            chunk = int(max(256 * 1024, (ctx.cfg.get("_chunk_mb", 8) * 1024 * 1024) // (256 * 1024) * (256 * 1024)))
            pos = offset
            while resource is None and pos < total:
                ctx.check_cancel()
                for data in read_chunks(ctx.file_path, pos, chunk):
                    end = pos + len(data) - 1
                    r = _raw(ctx, "PUT", session, content=data, headers={"Content-Length": str(len(data)), "Content-Range": "bytes %d-%d/%d" % (pos, end, total)})
                    if r.status_code in (200, 201):
                        resource, pos = json_of(r), total
                    elif r.status_code == 308:
                        pos = end + 1
                    elif r.status_code >= 500:
                        raise Transient("upload chunk failed (%d)" % r.status_code)
                    elif r.status_code == 429 or r.status_code == 403 and _quota_hint(403, r.text):
                        raise QuotaExceeded("YouTube upload quota reached", seconds_to_pacific_midnight())
                    else:
                        raise Rejected("upload rejected (%d): %s" % (r.status_code, r.text[:300]))
                    ctx.save("offset", pos)
                    ctx.progress(pos / total)
                    break
            if resource is None:                           # all bytes sent but final response not seen: ask the server
                _, resource = self._status(ctx, session, total)
            if resource is None:
                raise Transient("upload finished but YouTube has not confirmed the video yet")
            video_id = resource["id"]
            ctx.save("video_id", video_id)
        if ctx.thumb_path and not st.get("thumbnail_done") and not ctx.cfg.get("skip_thumbnail"):
            try:
                request(ctx, "POST", THUMB, params={"videoId": video_id, "uploadType": "media"},
                        headers={"Authorization": "Bearer " + ctx.tokens.access(), "Content-Type": "image/jpeg"}, content=open(ctx.thumb_path, "rb").read())
                ctx.save("thumbnail_done", True)
            except Exception as e:                         # the video is already published: never fail the whole job for a cover
                ctx.warn("Custom thumbnail was not set (%s). Set it in YouTube Studio." % str(e)[:160])
        return Result(video_id, "https://youtu.be/%s" % video_id, list(ctx.warnings))
