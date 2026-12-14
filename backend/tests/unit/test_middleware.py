"""Request-id propagation, error shape and unhandled-exception handling."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.errors import NotFoundError


class Payload(BaseModel):
    name: str


@pytest.fixture
def probe_client(app: FastAPI) -> Iterator[TestClient]:
    """App with extra routes that exercise each error path."""

    @app.get("/probe/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    @app.get("/probe/missing")
    async def missing() -> None:
        raise NotFoundError("Knowledge base not found", details={"id": "kb_1"})

    @app.post("/probe/validate")
    async def validate(payload: Payload) -> Payload:
        return payload

    with TestClient(app) as client:
        yield client


def test_request_id_is_generated(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32


def test_valid_client_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": "trace-abc.123"})
    assert response.headers["x-request-id"] == "trace-abc.123"


@pytest.mark.parametrize("bad_id", ["has space", "x" * 65, "inject\\nline", "a;b"])
def test_malformed_client_request_id_is_replaced(client: TestClient, bad_id: str) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": bad_id})
    assert response.headers["x-request-id"] != bad_id
    assert len(response.headers["x-request-id"]) == 32


def test_unhandled_exception_returns_generic_500(probe_client: TestClient) -> None:
    response = probe_client.get("/probe/boom", headers={"X-Request-ID": "req-500"})
    assert response.status_code == 500
    assert response.headers["x-request-id"] == "req-500"
    body = response.json()
    assert body == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred",
            "request_id": "req-500",
        }
    }
    assert "secret internal detail" not in response.text


def test_app_error_maps_to_status_and_code(probe_client: TestClient) -> None:
    response = probe_client.get("/probe/missing", headers={"X-Request-ID": "req-404"})
    assert response.status_code == 404
    assert response.json()["error"] == {
        "code": "not_found",
        "message": "Knowledge base not found",
        "request_id": "req-404",
        "details": {"id": "kb_1"},
    }


def test_validation_error_shape(probe_client: TestClient) -> None:
    response = probe_client.post("/probe/validate", json={"wrong": 1})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["request_id"] == response.headers["x-request-id"]
    assert error["details"][0]["loc"] == ["body", "name"]


def test_unknown_route_uses_error_shape(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_cors_allows_configured_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_rejects_unknown_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={"Origin": "http://evil.test", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in response.headers
