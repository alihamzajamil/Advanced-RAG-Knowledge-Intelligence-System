from __future__ import annotations

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app import __version__
from app.core.config import LLMSettings, Settings
from tests.fakes import create_test_app

pytestmark = pytest.mark.integration

LLM_URL = "http://llm.test:8080"


@pytest.fixture
def llm_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"llm": LLMSettings(base_url=LLM_URL)})  # type: ignore[arg-type]


def test_liveness(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app": "RAG Knowledge Intelligence",
        "version": __version__,
        "environment": "test",
    }


def test_lifespan_creates_data_dir(client: TestClient, settings: Settings) -> None:
    assert settings.data_dir.is_dir()


def test_ready_when_database_and_llm_are_up(llm_settings: Settings) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(f"{LLM_URL}/health").mock(
            return_value=httpx.Response(200, json={"status": "ok"})
        )
        with TestClient(create_test_app(llm_settings)) as client:
            response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["llm_server"]["status"] == "ok"


def test_degraded_when_llm_is_unreachable(client: TestClient) -> None:
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["llm_server"]["status"] == "unavailable"


def test_degraded_while_llm_model_is_loading(llm_settings: Settings) -> None:
    with respx.mock() as router:
        router.get(f"{LLM_URL}/health").mock(
            return_value=httpx.Response(503, json={"error": {"message": "Loading model"}})
        )
        with TestClient(create_test_app(llm_settings)) as client:
            response = client.get("/api/v1/health/ready")

    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["llm_server"] == {
        "status": "unavailable",
        "latency_ms": body["checks"]["llm_server"]["latency_ms"],
        "detail": "HTTP 503",
    }


def test_unavailable_when_database_is_down(app: FastAPI) -> None:
    with TestClient(app) as client:
        # Swap in an engine pointing at a path that cannot be opened.
        app.state.engine.dispose()
        app.state.engine = create_engine("sqlite:////nonexistent-dir/forbidden/rag.db")
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["database"]["status"] == "unavailable"
    assert body["checks"]["database"]["detail"] == "OperationalError"


def test_openapi_schema_is_served(client: TestClient) -> None:
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health/ready" in response.json()["paths"]
