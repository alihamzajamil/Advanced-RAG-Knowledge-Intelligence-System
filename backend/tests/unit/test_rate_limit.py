"""Token-bucket rate limiting: tiers, refill, client identity."""

import pytest

from app.core.config import RateLimitSettings
from app.core.rate_limit import RateLimiter, _client_id, tier_for


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.parametrize(
    ("method", "path", "tier"),
    [
        ("POST", "/api/v1/knowledge-bases/kb1/ask", "llm"),
        ("POST", "/api/v1/conversations/c1/messages", "llm"),
        ("POST", "/api/v1/knowledge-bases/kb1/search", "compute"),
        ("POST", "/api/v1/knowledge-bases/kb1/documents", "compute"),
        ("POST", "/api/v1/documents/d1/reprocess", "compute"),
        ("POST", "/api/v1/knowledge-bases/kb1/reprocess", "compute"),
        ("POST", "/api/v1/documents/d1/chunking/preview", "compute"),
        ("POST", "/api/v1/evaluations", "compute"),
        ("GET", "/api/v1/knowledge-bases/kb1/documents", "default"),
        ("GET", "/api/v1/evaluations", "default"),
        ("POST", "/api/v1/evaluations/r1/cancel", "default"),
        ("GET", "/api/v1/health", None),
        ("GET", "/api/v1/health/ready", None),
    ],
)
def test_requests_map_to_tiers(method: str, path: str, tier: str | None) -> None:
    assert tier_for(method, path) == tier


def test_bucket_allows_a_burst_then_refills_at_the_limit_rate() -> None:
    clock = Clock()
    limiter = RateLimiter(RateLimitSettings(llm_per_minute=3), clock)
    assert [limiter.acquire("a", "llm") for _ in range(3)] == [0, 0, 0]
    wait = limiter.acquire("a", "llm")
    assert wait == pytest.approx(20.0)  # one token per 20 s at 3/min
    clock.now += 20
    assert limiter.acquire("a", "llm") == 0
    assert limiter.acquire("a", "llm") > 0


def test_clients_and_tiers_have_separate_buckets() -> None:
    limiter = RateLimiter(RateLimitSettings(llm_per_minute=1), Clock())
    assert limiter.acquire("a", "llm") == 0
    assert limiter.acquire("a", "llm") > 0
    assert limiter.acquire("b", "llm") == 0  # another client
    assert limiter.acquire("a", "default") == 0  # another tier


def test_idle_buckets_are_forgotten() -> None:
    clock = Clock()
    limiter = RateLimiter(RateLimitSettings(), clock)
    limiter.acquire("a", "llm")
    clock.now += 601
    limiter.acquire("b", "llm")
    assert list(limiter._buckets) == [("b", "llm")]


def test_forwarded_for_is_used_only_when_trusted() -> None:
    scope = {
        "client": ("10.0.0.2", 5000),
        "headers": [(b"x-forwarded-for", b"203.0.113.9, 10.0.0.2")],
    }
    assert _client_id(scope, trust_forwarded_for=False) == "10.0.0.2"
    assert _client_id(scope, trust_forwarded_for=True) == "203.0.113.9"
    assert _client_id({"headers": []}, trust_forwarded_for=True) == "unknown"
