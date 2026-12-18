"""Rate limiting through the real application stack (middleware order, error body, CORS)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import RateLimitSettings, Settings
from tests.fakes import create_test_app


@pytest.fixture
def limited(settings: Settings) -> Iterator[TestClient]:
    settings.rate_limit = RateLimitSettings(compute_per_minute=2, default_per_minute=3)
    with TestClient(create_test_app(settings)) as client:
        yield client


def test_a_client_over_the_limit_gets_429_with_retry_after_and_request_id(
    limited: TestClient,
) -> None:
    kb = limited.post("/api/v1/knowledge-bases", json={"name": "kb"}).json()["id"]
    search = f"/api/v1/knowledge-bases/{kb}/search"
    assert [limited.post(search, json={"query": "x"}).status_code for _ in range(2)] == [200, 200]
    refused = limited.post(
        search,
        json={"query": "x"},
        headers={"Origin": "http://localhost:5173", "X-Request-ID": "probe-1"},
    )
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1
    assert refused.headers["x-request-id"] == "probe-1"
    assert refused.headers["access-control-allow-origin"] == "http://localhost:5173"
    error = refused.json()["error"]
    assert error["code"] == "rate_limited" and error["request_id"] == "probe-1"
    assert error["details"] == {"tier": "compute", "limit_per_minute": 2}


def test_health_is_never_limited(limited: TestClient) -> None:
    assert {limited.get("/api/v1/health").status_code for _ in range(10)} == {200}


def test_limits_can_be_disabled(settings: Settings) -> None:
    settings.rate_limit = RateLimitSettings(enabled=False, default_per_minute=1)
    with TestClient(create_test_app(settings)) as client:
        assert {client.get("/api/v1/knowledge-bases").status_code for _ in range(5)} == {200}


def test_every_response_forbids_content_sniffing(limited: TestClient) -> None:
    assert limited.get("/api/v1/health").headers["x-content-type-options"] == "nosniff"
    assert limited.get("/api/v1/nope").headers["x-content-type-options"] == "nosniff"
