"""FastAPI application factory.

``create_app`` wires infrastructure (settings, logging, database, shared HTTP client) and mounts
the routers. Shared resources live on ``app.state`` and are reached through dependencies, which
keeps handlers testable: tests build an app with their own :class:`Settings`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import (
    answers,
    chunks,
    conversations,
    evaluations,
    health,
    knowledge_bases,
    observability,
    search,
)
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.rate_limit import RateLimitMiddleware
from app.services.chunking.chunker import DocumentChunker
from app.services.container import build_services
from app.services.embeddings.base import Embedder
from app.services.evaluation.service import EvaluationService
from app.services.llm.client import LLMClient
from app.services.observability.service import ObservabilityService
from app.services.reranking.cross_encoder import Reranker

API_PREFIX = "/api/v1"
logger = get_logger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    chunker: DocumentChunker | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    llm: LLMClient | None = None,
) -> FastAPI:
    """Build a configured FastAPI application.

    ``chunker``, ``embedder``, ``reranker`` and ``llm`` replace the model-backed components
    (tests use model-free fakes); by default the configured local models are loaded on first
    use and the LLM is reached at ``settings.llm.base_url``.
    """
    settings = settings or get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        services = build_services(
            settings, chunker=chunker, embedder=embedder, reranker=reranker, llm=llm
        )
        app.state.services = services
        for name in (
            "engine",
            "session_factory",
            "vector_store",
            "indexer",
            "document_service",
            "knowledge_base_service",
            "chunking_service",
            "retrieval_service",
            "answer_service",
            "conversation_service",
        ):
            setattr(app.state, name, getattr(services, name))
        app.state.ingestion_worker = services.ingestion_worker
        evaluation_service = EvaluationService(
            services.session_factory,
            settings,
            embedder=services.embedder,
            reranker=lambda: services.retrieval_service.reranker,
            llm=services.llm,
            chunker=chunker,
        )
        app.state.evaluation_service = evaluation_service
        app.state.observability_service = ObservabilityService(
            services.session_factory, settings, services.llm
        )
        app.state.tracer = services.tracer
        # One pooled client for all outbound HTTP (llama-server); per-call timeouts are explicit.
        app.state.http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.llm.request_timeout_s)
        )
        logger.info(
            "app.startup",
            version=__version__,
            environment=settings.environment,
            data_dir=str(settings.data_dir),
            database=services.engine.url.render_as_string(hide_password=True),
            llm_base_url=str(settings.llm.base_url),
            vector_store="embedded" if services.vector_store.embedded else "server",
            collection=services.vector_store.collection,
            embedding_model=settings.embedding.model_name,
        )
        services.start()
        evaluation_service.start()
        try:
            yield
        finally:
            await app.state.http_client.aclose()
            evaluation_service.stop()
            services.close()
            logger.info("app.shutdown")

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs",
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    app.state.settings = settings

    # Innermost of the three, so a 429 still gets CORS headers (the browser can read it) and the
    # request id and access log line from the outer middleware.
    app.add_middleware(RateLimitMiddleware, settings=settings.rate_limit)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    # Added last so it is the outermost user middleware: it sees every request and response.
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    api.include_router(knowledge_bases.router)
    api.include_router(chunks.router)
    api.include_router(search.router)
    api.include_router(answers.router)
    api.include_router(conversations.router)
    api.include_router(evaluations.router)
    api.include_router(observability.router)
    app.include_router(api)
    return app


def get_app() -> FastAPI:
    """Uvicorn factory entry point: ``uvicorn app.main:get_app --factory``."""
    return create_app()
