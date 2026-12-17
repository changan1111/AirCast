"""Shared machinery for platform adapters: HTTP with error mapping, resumable progress, token access."""
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from .errors import (Ambiguous, Cancelled, Invalid, QuotaExceeded, RateLimited, Rejected, TokenExpired, Transient)

TIMEOUT = httpx.Timeout(connect=15.0, read=120.0, write=300.0, pool=15.0)


def make_http(transport=None):
    return httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=False)


@dataclass
class Issue:
    level: str          # error | warn
    code: str
    message: str


@dataclass
class Result:
    external_id: str
    external_url: str
    warnings: list = field(default_factory=list)


class Ctx:
    """What an adapter may use. All durable progress goes through save(): it is committed immediately."""

    def __init__(self, pub, account, export, http, tokens, saver, is_cancelled, progress, file_path, thumb_path, cfg):
        self.pub, self.account, self.export, self.http = pub, account, export, http
        self.tokens, self._saver, self._cancel, self._progress = tokens, saver, is_cancelled, progress
        self.file_path, self.thumb_path, self.cfg = file_path, thumb_path, cfg      # cfg = platform config merged with account config
        self.state = dict(pub["state_data"] or {})
        self.meta = pub["metadata"]
        self.warnings = []

    def save(self, key, value):
        self.state[key] = value
        self._saver(dict(self.state))

    def check_cancel(self):
        if self._cancel():
            raise Cancelled("cancelled by user")

    def progress(self, f):
        self._progress(f)

    def warn(self, text):
        self.warnings.append(text)


def _retry_after(resp, default):
    v = resp.headers.get("retry-after") or resp.headers.get("x-rate-limit-reset")
    try:
        x = float(v)
        if x > 1e9:                       # epoch seconds
            return max(5.0, x - time.time())
        return max(1.0, x)
    except (TypeError, ValueError):
        return default


def body_text(resp):
    try:
        return resp.text[:400]
    except Exception:
        return ""


def request(ctx, method, url, *, quota_hint=None, **kw):
    """One HTTP call with uniform error mapping. Never retries here: the caller's saved state makes retry safe."""
    try:
        resp = ctx.http.request(method, url, **kw)
    except (httpx.TimeoutException, httpx.TransportError) as e:
        raise Transient("network error: %s" % type(e).__name__)
    sc = resp.status_code
    if sc < 400:
        return resp
    text = body_text(resp)
    if sc == 401:
        raise TokenExpired("platform rejected the access token (401)")
    if sc == 429:
        raise RateLimited("rate limited (429)", _retry_after(resp, 900))
    if sc >= 500:
        raise Transient("platform error %d" % sc)
    if quota_hint and quota_hint(sc, text):
        raise QuotaExceeded("quota or upload limit reached: %s" % text[:200], _retry_after(resp, 3600))
    raise Rejected("platform returned %d: %s" % (sc, text[:300]))


def json_of(resp):
    try:
        return resp.json()
    except Exception:
        raise Transient("platform returned a non-JSON response")


def read_chunks(path, start, size):
    with open(path, "rb") as f:
        f.seek(start)
        while True:
            b = f.read(size)
            if not b:
                return
            yield b


def now():
    return datetime.now(timezone.utc)


class Adapter:
    platform = ""
    required_capabilities = ()

    def preflight(self, export, cfg):          # -> list[Issue]
        raise NotImplementedError

    def build_metadata(self, export, cfg, overrides):   # -> dict (what will be sent)
        raise NotImplementedError

    def test_connection(self, ctx):            # -> {"external_id","name"}
        raise NotImplementedError

    def publish(self, ctx):                    # -> Result
        raise NotImplementedError
