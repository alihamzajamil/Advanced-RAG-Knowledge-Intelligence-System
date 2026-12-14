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
from app.api import health, knowledge_bases
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.database.migrations import ensure_schema_current
from app.database.session import create_db_engine, create_session_factory
from app.services.ingestion.pipeline import ExtractionPipeline
from app.services.ingestion.service import DocumentService
from app.services.ingestion.storage import FileStorage
from app.services.ingestion.worker import IngestionWorker
from app.services.knowledge_bases import KnowledgeBaseService

API_PREFIX = "/api/v1"
logger = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a configured FastAPI application."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        engine = create_db_engine(settings.database_url)
        ensure_schema_current(engine)
        session_factory = create_session_factory(engine)
        app.state.engine = engine
        app.state.session_factory = session_factory

        storage = FileStorage(settings.uploads_dir)
        storage.ensure_dirs()
        document_service = DocumentService(
            session_factory, storage, ExtractionPipeline(settings.ingestion), settings.ingestion
        )
        worker = IngestionWorker(
            document_service.process, threads=settings.ingestion.worker_threads
        )
        document_service.attach_worker(worker)
        app.state.document_service = document_service
        app.state.knowledge_base_service = KnowledgeBaseService(session_factory, storage)
        app.state.ingestion_worker = worker
        # One pooled client for all outbound HTTP (llama-server); per-call timeouts are explicit.
        app.state.http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.llm.request_timeout_s)
        )
        logger.info(
            "app.startup",
            version=__version__,
            environment=settings.environment,
            data_dir=str(settings.data_dir),
            database=engine.url.render_as_string(hide_password=True),
            llm_base_url=str(settings.llm.base_url),
        )
        worker.start()
        document_service.recover_pending()
        try:
            yield
        finally:
            worker.stop()
            await app.state.http_client.aclose()
            engine.dispose()
            logger.info("app.shutdown")

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs",
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    # Added last so it is the outermost user middleware: it sees every request and response.
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    api.include_router(knowledge_bases.router)
    app.include_router(api)
    return app


def get_app() -> FastAPI:
    """Uvicorn factory entry point: ``uvicorn app.main:get_app --factory``."""
    return create_app()
