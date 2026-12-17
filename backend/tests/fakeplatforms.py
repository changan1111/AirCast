"""A fake of the four platform APIs (YouTube, Meta Graph/rupload, X, OAuth token endpoints) for httpx.MockTransport.

It models the behaviour the adapters rely on (resumable sessions, containers, single-use refresh tokens, 'already
published' errors) plus failure injection, so retry / duplicate / token / quota logic is tested deterministically.
It is NOT the real platforms: conformance with the real APIs must be proven with tools/publish_smoke_test.py.
"""
import json
import re
from urllib.parse import parse_qs, urlparse

import httpx


def J(status, obj=None, headers=None):
    return httpx.Response(status, json=obj if obj is not None else {}, headers=headers or {})


class Fake:
    def __init__(self):
        self.reset()

    def reset(self):
        self.calls = []
        self.valid_tokens = {"yt-token", "fb-token", "ig-token", "x-token"}
        self.refresh_tokens = {"yt-refresh": "yt-token-2", "x-refresh": "x-token-2"}
        self.used_refresh = set()
        # YouTube
        self.yt_sessions = {}          # uri -> {"received": int, "total": int, "meta": dict, "done": bool, "video": id}
        self.videos = []               # created videos
        self.yt_bytes_received_total = 0
        self.yt_fail_once_after = None   # cut the connection once after N bytes were received in a session
        self.yt_lose_final_response = False
        self.yt_quota_exhausted = False
        self.yt_thumb_fail = False
        self.yt_thumbs = []
        self.yt_reject_title = None
        # Meta
        self.fb_videos = {}
        self.fb_published = []
        self.fb_lose_finish_response = False
        self.ig_containers = {}
        self.ig_media = []
        self.ig_lose_publish_response = False
        self.ig_duplicate_caption = False
        self.meta_token_error = False
        self.meta_reject = None
        # X
        self.x_media = {}
        self.x_tweets = []
        self.x_lose_tweet_response = False
        self.x_dup_error = False
        self.x_reject_text = None
        self.x_rotating_used = set()
        # numbers read back (performance dashboard)
        self.yt_stats = {}              # video id -> statistics dict (strings, as YouTube sends them)
        self.x_metrics = {}             # tweet id -> public_metrics
        self.ig_stats = {}              # media id -> {views, reach, likes, comments, shares, saved}
        self.ig_insights_forbidden = False
        self.fb_stats = {}              # video id -> {views, likes, comments}
        self.fb_insights_forbidden = False

    # ------------------------------------------------------------------
    def transport(self):
        return httpx.MockTransport(self.handle)

    def count(self, pattern):
        return sum(1 for m, u in self.calls if re.search(pattern, "%s %s" % (m, u)))

    def handle(self, req: httpx.Request):
        url = str(req.url)
        self.calls.append((req.method, url.split("?")[0]))
        host = req.url.host
        if host == "oauth2.googleapis.com":
            return self.google_token(req)
        if host == "accounts.google.com":
            return J(200)
        if host in ("www.googleapis.com", "upload.fake"):
            return self.youtube(req)
        if host in ("graph.facebook.com", "rupload.facebook.com"):
            return self.meta(req)
        if host == "api.x.com":
            return self.x(req)
        return J(404, {"error": "unexpected host %s" % host})

    def bearer(self, req):
        a = req.headers.get("authorization", "")
        return a.split(" ", 1)[1] if " " in a else ""

    # ------------------------------------------------------------------ Google
    def google_token(self, req):
        form = parse_qs(req.content.decode())
        if form.get("grant_type") == ["authorization_code"]:
            if form.get("code") != ["good-code"]:
                return J(400, {"error": "invalid_grant"})
            self.valid_tokens.add("yt-new")
            return J(200, {"access_token": "yt-new", "refresh_token": "yt-new-refresh", "expires_in": 3600, "scope": "youtube.upload"})
        rt = form.get("refresh_token", [""])[0]
        if rt in self.refresh_tokens:
            tok = self.refresh_tokens[rt]
            self.valid_tokens.add(tok)
            return J(200, {"access_token": tok, "expires_in": 3600})
        return J(400, {"error": "invalid_grant"})

    # ------------------------------------------------------------------ YouTube
    def youtube(self, req):
        path, host = req.url.path, req.url.host
        if host == "upload.fake":                                   # resumable session URI (no auth needed)
            return self.yt_session(req)
        if self.bearer(req) not in self.valid_tokens:
            return J(401, {"error": {"code": 401, "message": "Invalid Credentials"}})
        if path.endswith("/channels"):
            return J(200, {"items": [{"id": "UCtest123", "snippet": {"title": "Test Channel"}}]})
        if path == "/upload/youtube/v3/videos":
            if self.yt_quota_exhausted:
                return J(403, {"error": {"errors": [{"reason": "quotaExceeded"}], "message": "quota"}})
            meta = json.loads(req.content)
            if self.yt_reject_title and self.yt_reject_title in meta["snippet"]["title"]:
                return J(400, {"error": {"message": "invalidTitle"}})
            uri = "https://upload.fake/yt/%d" % (len(self.yt_sessions) + 1)
            self.yt_sessions[uri] = {"received": 0, "total": int(req.headers["x-upload-content-length"]), "meta": meta, "done": False, "video": None,
                                     "params": dict(req.url.params)}
            return J(200, {}, {"Location": uri})
        if path == "/youtube/v3/videos" and req.method == "GET":
            ids = req.url.params.get("id", "").split(",")
            return J(200, {"items": [{"id": i, "statistics": self.yt_stats.get(i, {"viewCount": "0"})} for i in ids if any(v["id"] == i for v in self.videos)]})
        if path == "/upload/youtube/v3/thumbnails/set":
            if self.yt_thumb_fail:
                return J(400, {"error": {"message": "processing"}})
            self.yt_thumbs.append((req.url.params["videoId"], len(req.content)))
            return J(200, {"items": []})
        return J(404)

    def yt_session(self, req):
        uri = str(req.url)
        s = self.yt_sessions.get(uri)
        if not s:
            return J(404)
        cr = req.headers.get("content-range", "")
        m = re.match(r"bytes (\d+)-(\d+)/(\d+)", cr)
        if cr.startswith("bytes */"):                               # status query
            if s["done"]:
                return J(200, {"id": s["video"]})
            return J(308, {}, {"Range": "bytes=0-%d" % (s["received"] - 1)} if s["received"] else {})
        a, b, total = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if a != s["received"]:
            return J(400, {"error": "offset mismatch %d != %d" % (a, s["received"])})
        n = len(req.content)
        if self.yt_fail_once_after is not None and s["received"] + n > self.yt_fail_once_after:
            keep = max(0, self.yt_fail_once_after - s["received"])
            s["received"] += keep
            self.yt_bytes_received_total += keep
            self.yt_fail_once_after = None
            raise httpx.ConnectError("connection reset")
        s["received"] += n
        self.yt_bytes_received_total += n
        if s["received"] >= s["total"]:
            vid = "vid%03d" % (len(self.videos) + 1)
            s["done"], s["video"] = True, vid
            self.videos.append({"id": vid, "meta": s["meta"], "params": s["params"]})
            if self.yt_lose_final_response:
                self.yt_lose_final_response = False
                raise httpx.ReadTimeout("response lost")
            return J(200, {"id": vid})
        return J(308, {}, {"Range": "bytes=0-%d" % (s["received"] - 1)})

    # ------------------------------------------------------------------ Meta
    def meta_err(self, status, code, msg):
        return J(status, {"error": {"message": msg, "code": code}})

    def meta(self, req):
        path, host = req.url.path, req.url.host
        if host == "rupload.facebook.com":
            return self.rupload(req)
        if path.endswith("/oauth/access_token"):
            q = dict(req.url.params)
            if q.get("grant_type") == "fb_exchange_token":
                return J(200, {"access_token": "fb-long", "expires_in": 5184000})
            return J(200, {"access_token": "fb-short", "expires_in": 3600}) if q.get("code") == "good-code" else self.meta_err(400, 100, "bad code")
        if path.endswith("/me/accounts"):
            return J(200, {"data": [{"id": "PAGE1", "name": "Test Page", "access_token": "fb-token", "instagram_business_account": {"id": "IG1", "username": "testig"}}]})
        if self.meta_token_error or self.bearer(req) not in self.valid_tokens:
            return self.meta_err(400, 190, "Error validating access token: Session has expired")
        if self.meta_reject:
            return self.meta_err(400, 100, self.meta_reject)
        parts = [p for p in path.split("/") if p][1:]               # drop version
        q = dict(req.url.params)
        body = {}
        if req.content:
            try:
                body = json.loads(req.content)
            except Exception:
                body = {}
        body.update(q)
        method = req.method
        # --- Facebook reels
        if len(parts) == 2 and parts[1] == "video_reels" and method == "POST":
            if body.get("upload_phase") == "start":
                vid = "fbv%d" % (len(self.fb_videos) + 1)
                self.fb_videos[vid] = {"received": 0, "uploaded": False, "published": False, "meta": None}
                return J(200, {"video_id": vid, "upload_url": "https://rupload.facebook.com/video-upload/v25.0/%s" % vid})
            if body.get("upload_phase") == "finish":
                v = self.fb_videos[body["video_id"]]
                v["meta"] = {"title": body.get("title"), "description": body.get("description"), "state": body.get("video_state")}
                v["published"] = True
                self.fb_published.append(body["video_id"])
                if self.fb_lose_finish_response:
                    self.fb_lose_finish_response = False
                    raise httpx.ReadTimeout("lost")
                return J(200, {"success": True})
        if len(parts) == 1 and method == "GET" and parts[0] in self.fb_videos and q.get("fields", "").startswith("likes.summary"):
            st = self.fb_stats.get(parts[0], {})
            return J(200, {"likes": {"summary": {"total_count": st.get("likes", 0)}}, "comments": {"summary": {"total_count": st.get("comments", 0)}}})
        if len(parts) == 2 and parts[1] == "video_insights" and method == "GET" and parts[0] in self.fb_videos:
            if self.fb_insights_forbidden:
                return self.meta_err(400, 10, "(#10) Application does not have permission for this action")
            st = self.fb_stats.get(parts[0], {})
            if q.get("metric") == "fb_reels_total_plays" and "views" in st:
                return J(200, {"data": [{"name": "fb_reels_total_plays", "values": [{"value": st["views"]}]}]})
            return J(200, {"data": []})
        if len(parts) == 1 and method == "GET" and parts[0] in self.fb_videos:
            v = self.fb_videos[parts[0]]
            if q.get("fields") == "permalink_url":
                return J(200, {"permalink_url": "/reel/%s" % parts[0]})
            return J(200, {"status": {"uploading_phase": {"status": "complete" if v["uploaded"] else "in_progress", "bytes_transfered": v["received"]},
                                      "processing_phase": {"status": "complete"},
                                      "publishing_phase": {"status": "complete" if v["published"] else "not_started", "publish_status": "published" if v["published"] else "not_published"}}})
        if len(parts) == 1 and method == "GET" and parts[0] == "PAGE1":
            return J(200, {"id": "PAGE1", "name": "Test Page"})
        # --- Instagram
        if len(parts) == 2 and parts[1] == "media" and method == "POST":
            cid = "ig_c%d" % (len(self.ig_containers) + 1)
            self.ig_containers[cid] = {"caption": body.get("caption"), "received": 0, "uploaded": False, "published": False, "polls": 0, "thumb_offset": body.get("thumb_offset"), "body": body}
            return J(200, {"id": cid, "uri": "https://rupload.facebook.com/ig-api-upload/v25.0/%s" % cid})
        if len(parts) == 2 and parts[1] == "media" and method == "GET":
            return J(200, {"data": [{"id": m["id"], "permalink": m["permalink"], "caption": m["caption"], "timestamp": "2099-01-01T00:00:00+0000"} for m in reversed(self.ig_media)]})
        if len(parts) == 2 and parts[1] == "media_publish":
            c = self.ig_containers.get(body.get("creation_id"))
            if not c:
                return self.meta_err(400, 100, "bad creation_id")
            if c["published"]:
                return self.meta_err(400, 9007, "The media is already published")
            c["published"] = True
            mid = "ig_m%d" % (len(self.ig_media) + 1)
            self.ig_media.append({"id": mid, "caption": c["caption"], "permalink": "https://www.instagram.com/reel/%s/" % mid})
            if self.ig_duplicate_caption:
                self.ig_media.append({"id": mid + "b", "caption": c["caption"], "permalink": "https://www.instagram.com/reel/%sb/" % mid})
            if self.ig_lose_publish_response:
                self.ig_lose_publish_response = False
                raise httpx.ReadTimeout("lost")
            return J(200, {"id": mid})
        if len(parts) == 1 and method == "GET" and parts[0] in self.ig_containers:
            c = self.ig_containers[parts[0]]
            c["polls"] += 1
            code = "PUBLISHED" if c["published"] else ("IN_PROGRESS" if (not c["uploaded"] or c["polls"] < 2) else "FINISHED")
            return J(200, {"id": parts[0], "status_code": code, "status": code, "video_status": {"uploading_phase": {"bytes_transfered": c["received"]}}})
        if len(parts) == 1 and method == "GET" and parts[0].startswith("ig_m") and q.get("fields") == "like_count,comments_count":
            st = self.ig_stats.get(parts[0], {})
            return J(200, {"like_count": st.get("likes", 0), "comments_count": st.get("comments", 0)})
        if len(parts) == 2 and parts[1] == "insights" and method == "GET" and parts[0].startswith("ig_m"):
            if self.ig_insights_forbidden:
                return self.meta_err(400, 10, "(#10) Application does not have permission for this action")
            st = self.ig_stats.get(parts[0], {})
            return J(200, {"data": [{"name": n, "values": [{"value": st[n]}]} for n in q.get("metric", "").split(",") if n in st]})
        if len(parts) == 1 and method == "GET" and parts[0].startswith("ig_m"):
            m = next((x for x in self.ig_media if x["id"] == parts[0]), None)
            return J(200, {"permalink": m["permalink"]}) if m else J(404)
        if len(parts) == 1 and method == "GET" and parts[0] == "IG1":
            return J(200, {"id": "IG1", "username": "testig"})
        if parts and parts[-1] == "accounts":
            return J(200, {"data": [{"id": "PAGE1", "name": "Test Page", "access_token": "fb-token", "instagram_business_account": {"id": "IG1", "username": "testig"}}]})
        return J(404, {"error": {"message": "fake: unhandled %s %s" % (method, path), "code": 100}})

    def rupload(self, req):
        if not req.headers.get("authorization", "").startswith("OAuth ") or req.headers["authorization"][6:] not in self.valid_tokens:
            return self.meta_err(400, 190, "bad token")
        vid = req.url.path.rstrip("/").split("/")[-1]
        off = int(req.headers.get("offset", "0"))
        total = int(req.headers["file_size"])
        store = self.fb_videos if vid in self.fb_videos else self.ig_containers
        v = store[vid]
        data = req.read()
        if off != v["received"]:
            return self.meta_err(400, 100, "offset mismatch")
        v["received"] += len(data)
        v["uploaded"] = v["received"] >= total
        return J(200, {"success": True})

    # ------------------------------------------------------------------ X
    def x(self, req):
        path = req.url.path
        if path == "/2/oauth2/token":
            form = parse_qs(req.content.decode())
            if form.get("grant_type") == ["authorization_code"]:
                if form.get("code") != ["good-code"] or not form.get("code_verifier"):
                    return J(400, {"error": "invalid_grant"})
                self.valid_tokens.add("x-new")
                return J(200, {"access_token": "x-new", "refresh_token": "x-new-refresh", "expires_in": 7200, "scope": "tweet.write"})
            rt = form.get("refresh_token", [""])[0]
            if rt in self.x_rotating_used or rt not in ("x-refresh", "x-refresh-2"):
                return J(400, {"error": "invalid_request"})
            self.x_rotating_used.add(rt)
            new_at, new_rt = ("x-token-2", "x-refresh-2") if rt == "x-refresh" else ("x-token-3", "x-refresh-3")
            self.valid_tokens.add(new_at)
            return J(200, {"access_token": new_at, "refresh_token": new_rt, "expires_in": 7200})
        if self.bearer(req) not in self.valid_tokens:
            return J(401, {"title": "Unauthorized"})
        if path == "/2/users/me":
            return J(200, {"data": {"id": "123", "username": "testx"}})
        if path == "/2/media/upload/initialize":
            mid = "xm%d" % (len(self.x_media) + 1)
            body = json.loads(req.content)
            self.x_media[mid] = {"total": body["total_bytes"], "segments": {}, "finalized": False, "polls": 0}
            return J(200, {"data": {"id": mid, "media_key": "7_" + mid}})
        m = re.match(r"/2/media/upload/(\w+)/(append|finalize)$", path)
        if m:
            mid, act = m.groups()
            med = self.x_media[mid]
            if act == "append":
                form = req.read()
                idx = int(re.search(rb'name="segment_index"\r\n\r\n(\d+)', form).group(1))
                if idx in med["segments"]:
                    return J(400, {"detail": "segment already uploaded"})
                if idx != len(med["segments"]):
                    return J(400, {"detail": "segment out of order"})
                med["segments"][idx] = len(form)
                return J(204)
            med["finalized"] = True
            return J(200, {"data": {"id": mid, "processing_info": {"state": "pending", "check_after_secs": 0}}})
        if path == "/2/media/upload" and req.method == "GET":
            med = self.x_media[req.url.params["media_id"]]
            med["polls"] += 1
            return J(200, {"data": {"processing_info": {"state": "succeeded" if med["polls"] >= 1 else "in_progress", "check_after_secs": 0}}})
        if path == "/2/tweets" and req.method == "GET":
            ids = req.url.params.get("ids", "").split(",")
            return J(200, {"data": [{"id": i, "public_metrics": self.x_metrics.get(i, {"impression_count": 0})} for i in ids if any(t["id"] == i for t in self.x_tweets)]})
        if path == "/2/tweets":
            body = json.loads(req.content)
            if self.x_reject_text and self.x_reject_text in body["text"]:
                return J(403, {"detail": "You are not permitted to perform this action."})
            if self.x_dup_error or any(t["text"] == body["text"] for t in self.x_tweets):
                return J(403, {"detail": "You are not allowed to create a Tweet with duplicate content."})
            tid = "17%016d" % (len(self.x_tweets) + 1)
            self.x_tweets.append({"id": tid, "text": body["text"], "media": body["media"]["media_ids"]})
            if self.x_lose_tweet_response:
                self.x_lose_tweet_response = False
                raise httpx.ReadTimeout("lost")
            return J(201, {"data": {"id": tid, "text": body["text"]}})
        return J(404)
