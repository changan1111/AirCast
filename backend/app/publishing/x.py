"""X API v2: chunked media upload (initialize / append / finalize / status) then POST /2/tweets.

Verified against docs.x.com on 2026-12-11. Command-style INIT/APPEND/FINALIZE on /2/media/upload is the OLD protocol;
the v2 flow uses dedicated paths. Segments <= 5 MB. A successful upload can still be rejected when attached to a post.
"""
import os
import time

from .base import Adapter, Issue, Result, json_of, read_chunks, request
from .errors import Ambiguous, Invalid, RateLimited, Rejected, TokenExpired, Transient
from .youtube import total_seconds

API = "https://api.x.com"


def _hint_dup(sc, text):
    return False


class X(Adapter):
    platform = "x"

    def preflight(self, ex, cfg):
        out = []
        text = self._text(ex, cfg, None)
        if not text:
            out.append(Issue("error", "text_required", "A title is required (it becomes the post text)."))
        if len(text) > cfg["text_max"]:
            out.append(Issue("error", "text_too_long", "Post text is %d characters; the limit is %d (longer posts need Premium). Shorten the title." % (len(text), cfg["text_max"])))
        d = total_seconds(ex)
        if d > cfg["video_max_seconds"]:
            out.append(Issue("error", "duration", "Video is %.0f s; configured X limit is %d s (Admin → Publishing)." % (d, cfg["video_max_seconds"])))
        if (ex.get("output_size") or 0) > cfg["video_max_gb"] * 1024 ** 3:
            out.append(Issue("error", "file_too_large", "File exceeds %d GB." % cfg["video_max_gb"]))
        return out

    def _text(self, ex, cfg, o):
        o = o or {}
        t = (o.get("title") or ex.get("title") or "").strip()
        if cfg.get("include_description"):
            d = (o.get("description") if o.get("description") is not None else ex.get("description") or "").strip()
            if d:
                t = (t + "\n" + d.splitlines()[0]).strip()
        return t

    def build_metadata(self, ex, cfg, overrides):
        return {"text": self._text(ex, cfg, overrides), "media_category": cfg["media_category"]}

    def _h(self, ctx):
        return {"Authorization": "Bearer " + ctx.tokens.access()}

    def test_connection(self, ctx):
        j = json_of(request(ctx, "GET", API + "/2/users/me", headers=self._h(ctx))).get("data", {})
        return {"external_id": j["id"], "name": "@" + j.get("username", "")}

    def publish(self, ctx):
        st, m = ctx.state, ctx.meta
        total = os.path.getsize(ctx.file_path)
        seg = 4 * 1024 * 1024
        if not st.get("media_id"):
            j = json_of(request(ctx, "POST", API + "/2/media/upload/initialize", headers=self._h(ctx),
                                json={"media_type": "video/mp4", "total_bytes": total, "media_category": m["media_category"]}))
            ctx.save("media_id", j["data"]["id"])
            ctx.save("next_segment", 0)
        mid = st["media_id"]
        if not st.get("finalized"):
            idx = int(st.get("next_segment", 0))
            for data in read_chunks(ctx.file_path, idx * seg, seg):
                ctx.check_cancel()
                request(ctx, "POST", "%s/2/media/upload/%s/append" % (API, mid), headers=self._h(ctx),
                        data={"segment_index": str(idx)}, files={"media": ("chunk.bin", data, "application/octet-stream")})
                idx += 1
                ctx.save("next_segment", idx)
                ctx.progress(min(0.85, idx * seg / total))
            j = json_of(request(ctx, "POST", "%s/2/media/upload/%s/finalize" % (API, mid), headers=self._h(ctx)))
            ctx.save("finalized", True)
            info = (j.get("data") or {}).get("processing_info")
        else:
            info = {"state": "pending", "check_after_secs": 1}
        for _ in range(ctx.cfg.get("_poll_tries", 90)):
            if not info or info.get("state") == "succeeded":
                break
            if info.get("state") == "failed":
                raise Rejected("X could not process the video: %s" % (info.get("error") or {}).get("message", info))
            ctx.check_cancel()
            time.sleep(min(float(info.get("check_after_secs", 3)), ctx.cfg.get("_poll_sleep", 10)))
            j = json_of(request(ctx, "GET", API + "/2/media/upload", headers=self._h(ctx), params={"command": "STATUS", "media_id": mid}))
            info = (j.get("data") or {}).get("processing_info")
        else:
            raise Transient("X is still processing the video")
        if not st.get("tweet_id"):
            if st.get("intent") == "posting":
                raise Ambiguous("A previous attempt may already have created the post on X (the response was lost). Check the account, then use 'Mark as published' or 'Retry anyway'.")
            ctx.save("intent", "posting")
            try:
                r = request(ctx, "POST", API + "/2/tweets", headers=self._h(ctx), json={"text": m["text"], "media": {"media_ids": [mid]}})
            except Transient:
                # network failure AFTER sending: the post may exist. Keep the marker: only a person may decide what happens next.
                raise Ambiguous("The request to create the post timed out or failed on the network. It may have been created on X. Check the account, then use 'Mark as published' or 'Retry anyway'.")
            except Rejected as e:
                if "duplicate" in str(e).lower():
                    raise Ambiguous("X reports duplicate content: this text was probably already posted. Check the account.")
                ctx.save("intent", None)           # definitive refusal: nothing was posted, a plain retry is safe
                raise
            except (TokenExpired, RateLimited):
                ctx.save("intent", None)           # refused before processing: nothing was posted
                raise
            tid = json_of(r)["data"]["id"]
            ctx.save("tweet_id", tid)
        tid = st["tweet_id"]
        return Result(tid, "https://x.com/i/status/%s" % tid, list(ctx.warnings))
