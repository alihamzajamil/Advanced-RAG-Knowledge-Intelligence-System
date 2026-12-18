"""Liveness and readiness endpoints."""

from __future__ import annotations

import time

import httpx
from fastapi import APIRouter, Request, Response, status
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from app import __version__
from app.core.config import Settings
from app.core.logging import get_logger
from app.database.session import check_database
from app.schemas.health import DependencyStatus, HealthResponse, ReadinessResponse
from app.services.vectorstore.qdrant import QdrantVectorStore

router = APIRouter(prefix="/health", tags=["health"])
logger = get_logger(__name__)


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


async def _check_database(engine: Engine) -> DependencyStatus:
    start = time.perf_counter()
    try:
        await run_in_threadpool(check_database, engine)
    except Exception as exc:
        logger.warning("health.database_unavailable", error=str(exc))
        return DependencyStatus(
            status="unavailable", latency_ms=_elapsed_ms(start), detail=type(exc).__name__
        )
    return DependencyStatus(status="ok", latency_ms=_elapsed_ms(start))


async def _check_vector_store(store: QdrantVectorStore) -> DependencyStatus:
    start = time.perf_counter()
    ok, detail = await run_in_threadpool(store.health)
    if not ok:
        logger.warning("health.vector_store_unavailable", detail=detail)
    return DependencyStatus(
        status="ok" if ok else "unavailable", latency_ms=_elapsed_ms(start), detail=detail
    )


async def _check_llm_server(client: httpx.AsyncClient, settings: Settings) -> DependencyStatus:
    """llama-server answers ``GET /health`` with 200 once the model is loaded, 503 while loading."""
    start = time.perf_counter()
    url = f"{str(settings.llm.base_url).rstrip('/')}/health"
    try:
        response = await client.get(url, timeout=settings.llm.health_timeout_s)
    except httpx.HTTPError as exc:
        return DependencyStatus(
            status="unavailable", latency_ms=_elapsed_ms(start), detail=type(exc).__name__
        )
    if response.status_code != status.HTTP_200_OK:
        return DependencyStatus(
            status="unavailable",
            latency_ms=_elapsed_ms(start),
            detail=f"HTTP {response.status_code}",
        )
    return DependencyStatus(status="ok", latency_ms=_elapsed_ms(start))


@router.get("", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    """Liveness probe: cheap, checks nothing external."""
    settings: Settings = request.app.state.settings
    return HealthResponse(
        status="ok", app=settings.app_name, version=__version__, environment=settings.environment
    )


@router.get("/ready", response_model=ReadinessResponse)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    """Readiness probe.

    The database and the vector store are required (503 when either is down). The LLM server is
    optional for readiness: without it the API still manages, indexes and searches documents,
    so the status is ``degraded`` with HTTP 200.
    """
    settings: Settings = request.app.state.settings
    database = await _check_database(request.app.state.engine)
    vector_store = await _check_vector_store(request.app.state.vector_store)
    llm_server = await _check_llm_server(request.app.state.http_client, settings)

    if database.status != "ok" or vector_store.status != "ok":
        overall = "unavailable"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    elif llm_server.status != "ok":
        overall = "degraded"
    else:
        overall = "ready"
    return ReadinessResponse(
        status=overall,
        checks={"database": database, "vector_store": vector_store, "llm_server": llm_server},
    )
