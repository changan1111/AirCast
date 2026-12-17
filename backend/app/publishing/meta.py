"""Facebook Page Reels and Instagram Reels via the Graph API (resumable upload on rupload.facebook.com).

Verified against Meta's current docs (Reels Publishing API updated 2026-07-30; Instagram content publishing):
Facebook: POST /{page}/video_reels upload_phase=start -> upload to upload_url -> finish with video_state=PUBLISHED; 30 API posts / 24 h.
Instagram: POST /{ig}/media upload_type=resumable -> upload to rupload.facebook.com/ig-api-upload/{ver}/{container} -> poll status_code
           -> POST /{ig}/media_publish; containers expire after 24 h. Resumable upload needs Facebook Login for Business.
"""
import os
import time

import httpx

from .base import Adapter, Issue, Result, json_of, read_chunks, request
from .errors import Ambiguous, Invalid, QuotaExceeded, RateLimited, Rejected, TokenExpired, Transient
from .youtube import total_seconds

GRAPH = "https://graph.facebook.com"
RUPLOAD = "https://rupload.facebook.com"
TOKEN_CODES = {190, 102, 463, 467, 459}
RATE_CODES = {4, 17, 32, 613, 80001, 80002, 80006}


def gurl(ctx, path):
    return "%s/%s/%s" % (ctx.cfg.get("_graph_base", GRAPH), ctx.cfg.get("_graph_version", "v25.0"), path.lstrip("/"))


def graph(ctx, method, path, **kw):
    """Graph call with Meta's error model (HTTP 400 + error.code) mapped to our taxonomy."""
    headers = dict(kw.pop("headers", {}))
    headers["Authorization"] = "Bearer " + ctx.tokens.access()
    try:
        r = ctx.http.request(method, gurl(ctx, path), headers=headers, **kw)
    except (httpx.TimeoutException, httpx.TransportError) as e:
        raise Transient("network error: %s" % type(e).__name__)
    return _map(r)


def _map(r):
    if r.status_code < 400:
        return r
    code, msg = None, r.text[:300]
    try:
        err = r.json().get("error", {})
        code, msg = err.get("code"), "%s (code %s)" % (err.get("message", ""), err.get("code"))
    except Exception:
        pass
    if r.status_code == 401 or code in TOKEN_CODES:
        raise TokenExpired("Meta rejected the access token: %s" % msg)
    if r.status_code == 429 or code in RATE_CODES:
        raise RateLimited("Meta rate limit: %s" % msg, 1800)
    if r.status_code >= 500:
        raise Transient("Meta error %d" % r.status_code)
    raise Rejected("Meta returned %d: %s" % (r.status_code, msg))


def _stream(path, start):
    yield from read_chunks(path, start, 1024 * 1024)


def _upload(ctx, url, offset, total):
    try:
        r = ctx.http.request("POST", url, headers={"Authorization": "OAuth " + ctx.tokens.access(), "offset": str(offset), "file_size": str(total)},
                             content=_stream(ctx.file_path, offset))
    except (httpx.TimeoutException, httpx.TransportError) as e:
        raise Transient("network error during upload: %s" % type(e).__name__)
    return _map(r)


class Facebook(Adapter):
    platform = "facebook"

    def preflight(self, ex, cfg):
        out = []
        if ex["preset"] != "vertical":
            out.append(Issue("error", "needs_vertical", "Facebook Reels require 9:16 video. Export the 9:16 format."))
        title = (ex.get("title") or "").strip()
        if not title:
            out.append(Issue("error", "title_required", "A title is required."))
        if len(title) > cfg["title_max"]:
            out.append(Issue("error", "title_too_long", "Title longer than %d characters." % cfg["title_max"]))
        d = total_seconds(ex)
        if d > cfg["reel_max_seconds"] or d < cfg["reel_min_seconds"]:
            out.append(Issue("error", "duration", "Reel length must be %d-%d s (this one is %.1f s). Limits are configurable in Admin → Publishing." % (cfg["reel_min_seconds"], cfg["reel_max_seconds"], d)))
        return out

    def build_metadata(self, ex, cfg, overrides):
        o = overrides or {}
        title = (o.get("title") or ex.get("title") or "").strip()
        desc = o.get("description") if o.get("description") is not None else (ex.get("description") or "")
        return {"title": title, "description": ((title + "\n\n" + desc).strip())[:cfg["description_max"]]}

    def test_connection(self, ctx):
        r = graph(ctx, "GET", ctx.account["external_id"], params={"fields": "id,name"})
        j = json_of(r)
        return {"external_id": j["id"], "name": j.get("name", "")}

    def _status(self, ctx, video_id):
        return json_of(graph(ctx, "GET", video_id, params={"fields": "status"})).get("status", {})

    def publish(self, ctx):
        st, m, page = ctx.state, ctx.meta, ctx.account["external_id"]
        total = os.path.getsize(ctx.file_path)
        if not st.get("video_id"):
            j = json_of(graph(ctx, "POST", "%s/video_reels" % page, json={"upload_phase": "start"}))
            ctx.save("upload_url", j["upload_url"])
            ctx.save("video_id", j["video_id"])
        vid = st["video_id"]
        if not st.get("uploaded"):
            off = 0
            if st.get("upload_started"):
                off = int(self._status(ctx, vid).get("uploading_phase", {}).get("bytes_transfered", 0) or 0)
            ctx.save("upload_started", True)
            ctx.check_cancel()
            _upload(ctx, st["upload_url"], off, total)
            ctx.save("uploaded", True)
            ctx.progress(0.9)
        status = self._status(ctx, vid)
        pub_phase = status.get("publishing_phase", {})
        if not (pub_phase.get("publish_status") == "published" or pub_phase.get("status") == "complete"):
            perr = status.get("processing_phase", {}).get("error")
            if perr:
                raise Rejected("Facebook processing failed: %s" % perr.get("message", perr))
            if not st.get("finished"):
                ctx.save("intent", "finishing")
                j = json_of(graph(ctx, "POST", "%s/video_reels" % page, params={"video_id": vid, "upload_phase": "finish", "video_state": "PUBLISHED",
                                                                                 "description": m["description"], "title": m["title"]}))
                if not j.get("success"):
                    raise Rejected("Facebook did not accept the publish request: %s" % j)
                ctx.save("finished", True)
        for _ in range(ctx.cfg.get("_poll_tries", 60)):
            ctx.check_cancel()
            status = self._status(ctx, vid)
            pp = status.get("publishing_phase", {})
            err = status.get("processing_phase", {}).get("error")
            if err:
                raise Rejected("Facebook processing failed: %s" % err.get("message", err))
            if pp.get("publish_status") == "published" or pp.get("status") == "complete":
                break
            time.sleep(ctx.cfg.get("_poll_sleep", 5))
        else:
            raise Transient("Facebook is still processing the reel")
        url = "https://www.facebook.com/reel/%s" % vid
        try:
            link = json_of(graph(ctx, "GET", vid, params={"fields": "permalink_url"})).get("permalink_url")
            if link:
                url = link if link.startswith("http") else "https://www.facebook.com" + link
        except Exception:
            pass
        return Result(vid, url, list(ctx.warnings))


class Instagram(Adapter):
    platform = "instagram"

    def preflight(self, ex, cfg):
        out = []
        if ex["preset"] != "vertical":
            out.append(Issue("error", "needs_vertical", "Instagram Reels require 9:16 video. Export the 9:16 format."))
        title = (ex.get("title") or "").strip()
        if not title:
            out.append(Issue("error", "title_required", "A title is required (used as the caption's first line)."))
        d = total_seconds(ex)
        if d > cfg["reel_max_seconds"] or d < cfg["reel_min_seconds"]:
            out.append(Issue("error", "duration", "Reel length must be %d-%d s (this one is %.1f s). Limits are configurable in Admin → Publishing." % (cfg["reel_min_seconds"], cfg["reel_max_seconds"], d)))
        if ex.get("thumbnail_source") == "upload":
            out.append(Issue("warn", "cover_upload", "Instagram can only use a frame of the video as cover; the uploaded thumbnail image will not be used."))
        return out

    def build_metadata(self, ex, cfg, overrides):
        o = overrides or {}
        title = (o.get("title") or ex.get("title") or "").strip()
        desc = o.get("description") if o.get("description") is not None else (ex.get("description") or "")
        md = {"caption": ((title + "\n\n" + desc).strip())[:cfg["caption_max"]], "share_to_feed": bool(cfg["share_to_feed"])}
        if ex.get("thumbnail_source") in ("frame", "auto") and ex.get("thumbnail_frame") is not None:
            md["thumb_offset_ms"] = int(round(ex["thumbnail_frame"] * 1000.0 * ex["fps_den"] / ex["fps_num"]))
        return md

    def test_connection(self, ctx):
        r = graph(ctx, "GET", ctx.account["external_id"], params={"fields": "id,username"})
        j = json_of(r)
        return {"external_id": j["id"], "name": j.get("username", "")}

    def _container(self, ctx, cid):
        return json_of(graph(ctx, "GET", cid, params={"fields": "id,status,status_code,video_status"}))

    def _reconcile(self, ctx):
        """The container says PUBLISHED but we never saw the media id: find it, or ask a human. Never publish twice."""
        j = json_of(graph(ctx, "GET", "%s/media" % ctx.account["external_id"], params={"fields": "id,permalink,caption,timestamp,media_product_type", "limit": 10}))
        cap = (ctx.meta["caption"] or "")[:40]
        started = ctx.pub["started_at"]
        hits = [x for x in j.get("data", []) if (x.get("caption") or "")[:40] == cap]
        if started is not None:
            from datetime import datetime, timedelta
            def ts(x):
                try:
                    return datetime.strptime(x["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
                except Exception:
                    return None
            hits = [x for x in hits if ts(x) is None or ts(x) >= started - timedelta(minutes=10)]
        if len(hits) == 1:
            return hits[0]["id"], hits[0].get("permalink")
        raise Ambiguous("Instagram reports this reel as published but its ID could not be matched uniquely. Check the Instagram account, then use 'Mark as published' or 'Retry anyway'.")

    def publish(self, ctx):
        st, m, ig = ctx.state, ctx.meta, ctx.account["external_id"]
        total = os.path.getsize(ctx.file_path)
        if not st.get("container_id"):
            body = {"media_type": "REELS", "upload_type": "resumable", "caption": m["caption"], "share_to_feed": m["share_to_feed"]}
            if m.get("thumb_offset_ms") is not None:
                body["thumb_offset"] = m["thumb_offset_ms"]
            j = json_of(graph(ctx, "POST", "%s/media" % ig, json=body))
            ctx.save("container_id", j["id"])
            ctx.save("upload_uri", j.get("uri") or "%s/ig-api-upload/%s/%s" % (RUPLOAD, ctx.cfg.get("_graph_version", "v25.0"), j["id"]))
        cid = st["container_id"]
        if not st.get("uploaded"):
            off = 0
            if st.get("upload_started"):
                vs = self._container(ctx, cid).get("video_status") or {}
                off = int((vs.get("uploading_phase") or {}).get("bytes_transfered", 0) or 0)
            ctx.save("upload_started", True)
            ctx.check_cancel()
            _upload(ctx, st["upload_uri"], off, total)
            ctx.save("uploaded", True)
            ctx.progress(0.8)
        code = None
        for _ in range(ctx.cfg.get("_poll_tries", 120)):
            ctx.check_cancel()
            c = self._container(ctx, cid)
            code = c.get("status_code")
            if code in ("FINISHED", "PUBLISHED"):
                break
            if code == "ERROR":
                raise Rejected("Instagram could not process the video: %s" % c.get("status", ""))
            if code == "EXPIRED":
                ctx.save("container_id", None)
                ctx.save("uploaded", False)
                ctx.save("upload_started", False)
                raise Rejected("The Instagram upload container expired (24 h). Retry to start a fresh upload.")
            time.sleep(ctx.cfg.get("_poll_sleep", 5))
        else:
            raise Transient("Instagram is still processing the video")
        if code == "PUBLISHED":
            media_id, link = (st.get("media_id"), None) if st.get("media_id") else self._reconcile(ctx)
        else:
            ctx.save("intent", "publishing")
            j = json_of(graph(ctx, "POST", "%s/media_publish" % ig, json={"creation_id": cid}))
            media_id, link = j["id"], None
            ctx.save("media_id", media_id)
        if not link:
            try:
                link = json_of(graph(ctx, "GET", media_id, params={"fields": "permalink"})).get("permalink")
            except Exception:
                pass
        return Result(media_id, link or "https://www.instagram.com/reel/", list(ctx.warnings))
