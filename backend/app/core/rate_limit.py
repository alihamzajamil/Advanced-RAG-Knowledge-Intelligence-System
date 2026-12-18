"""Per-client API rate limiting.

A plain ASGI middleware (like the request-context middleware) so streamed answers pass through
untouched. Each client gets one token bucket per tier; a request takes a token and is refused
with 429 and ``Retry-After`` when its bucket is empty. Buckets live in process memory: that
fits this single-process, local deployment, and it is not shared between processes or hosts.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import RateLimitSettings
from app.core.errors import error_body

Tier = Literal["llm", "compute", "default"]

_ID = r"[^/]+"
_TIERS: list[tuple[str, re.Pattern[str], Tier]] = [
    ("POST", re.compile(rf"/knowledge-bases/{_ID}/ask$"), "llm"),
    ("POST", re.compile(rf"/conversations/{_ID}/messages$"), "llm"),
    ("POST", re.compile(rf"/knowledge-bases/{_ID}/search$"), "compute"),
    ("POST", re.compile(rf"/knowledge-bases/{_ID}/documents$"), "compute"),
    ("POST", re.compile(rf"/(?:knowledge-bases|documents)/{_ID}/reprocess$"), "compute"),
    ("POST", re.compile(rf"/documents/{_ID}/chunking/(?:compare|preview)$"), "compute"),
    ("POST", re.compile(r"/evaluations$"), "compute"),
]
_EXEMPT = re.compile(r"/health(?:/ready)?$")
# Forget buckets idle this long (they would be full again anyway).
_IDLE_S = 600.0


def tier_for(method: str, path: str) -> Tier | None:
    """The bucket a request draws from, or None if it is never limited."""
    if _EXEMPT.search(path):
        return None
    for tier_method, pattern, tier in _TIERS:
        if method == tier_method and pattern.search(path):
            return tier
    return "default"


@dataclass
class _Bucket:
    tokens: float
    updated: float


class RateLimiter:
    """Token buckets keyed by (client, tier)."""

    def __init__(
        self, settings: RateLimitSettings, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limits: dict[Tier, int] = {
            "llm": settings.llm_per_minute,
            "compute": settings.compute_per_minute,
            "default": settings.default_per_minute,
        }
        self._clock = clock
        self._buckets: dict[tuple[str, Tier], _Bucket] = {}
        self._last_sweep = clock()

    def limit(self, tier: Tier) -> int:
        return self._limits[tier]

    def acquire(self, client: str, tier: Tier) -> float:
        """Take a token. Returns 0 if allowed, else the seconds until one is available."""
        now = self._clock()
        self._sweep(now)
        capacity = self._limits[tier]
        rate = capacity / 60.0
        bucket = self._buckets.get((client, tier))
        if bucket is None:
            bucket = self._buckets[(client, tier)] = _Bucket(tokens=capacity, updated=now)
        else:
            bucket.tokens = min(capacity, bucket.tokens + (now - bucket.updated) * rate)
            bucket.updated = now
        if bucket.tokens >= 1:
            bucket.tokens -= 1
            return 0.0
        return (1 - bucket.tokens) / rate

    def _sweep(self, now: float) -> None:
        if now - self._last_sweep < _IDLE_S:
            return
        self._last_sweep = now
        stale = [key for key, b in self._buckets.items() if now - b.updated > _IDLE_S]
        for key in stale:
            del self._buckets[key]


def _client_id(scope: Scope, trust_forwarded_for: bool) -> str:
    if trust_forwarded_for:
        for name, value in scope.get("headers", []):
            if name == b"x-forwarded-for":
                first = bytes(value).decode("latin-1").split(",")[0].strip()
                if first:
                    return first
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, settings: RateLimitSettings) -> None:
        self.app = app
        self._settings = settings
        self.limiter = RateLimiter(settings)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._settings.enabled:
            await self.app(scope, receive, send)
            return
        tier = tier_for(scope["method"], scope["path"])
        if tier is None:
            await self.app(scope, receive, send)
            return
        client = _client_id(scope, self._settings.trust_forwarded_for)
        wait = self.limiter.acquire(client, tier)
        if wait <= 0:
            await self.app(scope, receive, send)
            return
        retry_after = max(1, math.ceil(wait))
        request_id = scope.get("state", {}).get("request_id")
        body = error_body(
            "rate_limited",
            f"Too many requests: the limit is {self.limiter.limit(tier)} per minute for this "
            f"kind of request. Retry in {retry_after} s.",
            request_id,
            {"tier": tier, "limit_per_minute": self.limiter.limit(tier)},
        )
        payload = json.dumps(body).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode()),
                    (b"retry-after", str(retry_after).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})
