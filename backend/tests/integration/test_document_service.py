"""DocumentService processing edge cases, driven directly (no HTTP, no worker threads)."""

from __future__ import annotations

import io
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.database.session import create_db_engine, create_session_factory
from app.models.document import Document, DocumentFormat, DocumentStatus
from app.models.knowledge_base import KnowledgeBase
from app.services.ingestion.pipeline import ExtractionPipeline
from app.services.ingestion.service import DocumentService, IncomingFile
from app.services.ingestion.storage import FileStorage
from app.services.ingestion.types import ExtractedDocument
from tests.fakes import make_indexer, make_test_chunker

pytestmark = pytest.mark.integration


class StubPipeline(ExtractionPipeline):
    """Pipeline whose ``run`` is replaced by a test-supplied function."""

    def __init__(
        self, settings: Settings, run: Callable[[Path, DocumentFormat], ExtractedDocument]
    ):
        super().__init__(settings.ingestion)
        self._run = run

    def run(self, path: Path, doc_format: DocumentFormat) -> ExtractedDocument:
        return self._run(path, doc_format)


class ManualWorker:
    """Collects submitted ids; tests call ``service.process`` themselves."""

    def __init__(self) -> None:
        self.submitted: list[str] = []

    def submit(self, document_id: str) -> None:
        self.submitted.append(document_id)


@pytest.fixture
def sessions(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = create_db_engine(settings.database_url)
    yield create_session_factory(engine)
    engine.dispose()


def make_service(
    settings: Settings,
    sessions: sessionmaker[Session],
    run: Callable[[Path, DocumentFormat], ExtractedDocument],
) -> tuple[DocumentService, ManualWorker]:
    service = DocumentService(
        sessions,
        FileStorage(settings.uploads_dir),
        StubPipeline(settings, run),
        settings.ingestion,
        make_test_chunker(),
        settings.chunking,
        make_indexer(settings),
    )
    worker = ManualWorker()
    service.attach_worker(worker)  # type: ignore[arg-type]
    return service, worker


def upload_one(service: DocumentService, sessions: sessionmaker[Session]) -> str:
    with sessions() as session:
        kb = KnowledgeBase(name="kb")
        session.add(kb)
        session.commit()
        kb_id = kb.id
    result = service.upload(kb_id, [IncomingFile("notes.txt", io.BytesIO(b"hello world"))])
    return result.accepted[0].id


def status_of(sessions: sessionmaker[Session], document_id: str) -> Document | None:
    with sessions() as session:
        return session.get(Document, document_id)


def test_unexpected_pipeline_crash_marks_document_failed_without_details(
    settings: Settings, sessions: sessionmaker[Session]
) -> None:
    def crash(_path: Path, _format: DocumentFormat) -> ExtractedDocument:
        raise RuntimeError("internal path /secret/location leaked?")

    service, _ = make_service(settings, sessions, crash)
    document_id = upload_one(service, sessions)
    service.process(document_id)

    document = status_of(sessions, document_id)
    assert document is not None
    assert document.status is DocumentStatus.FAILED
    assert document.error_code == "internal_error"
    assert "/secret" not in (document.error_message or "")


def test_document_deleted_during_processing_is_discarded(
    settings: Settings, sessions: sessionmaker[Session]
) -> None:
    real = ExtractionPipeline(settings.ingestion)
    started = threading.Event()
    release = threading.Event()

    def slow(path: Path, doc_format: DocumentFormat) -> ExtractedDocument:
        started.set()
        release.wait(5)
        return real.run(path, doc_format)

    service, _ = make_service(settings, sessions, slow)
    document_id = upload_one(service, sessions)
    thread = threading.Thread(target=service.process, args=(document_id,))
    thread.start()
    assert started.wait(5)
    service.delete(document_id)
    release.set()
    thread.join(5)

    assert status_of(sessions, document_id) is None


def test_process_ignores_documents_that_are_not_queued(
    settings: Settings, sessions: sessionmaker[Session]
) -> None:
    calls: list[Path] = []

    def record(path: Path, doc_format: DocumentFormat) -> ExtractedDocument:
        calls.append(path)
        return ExtractionPipeline(settings.ingestion).run(path, doc_format)

    service, _ = make_service(settings, sessions, record)
    document_id = upload_one(service, sessions)
    service.process(document_id)
    service.process(document_id)  # duplicate submission: already ready, must not reprocess
    service.process("missing-id")

    assert len(calls) == 1
    document = status_of(sessions, document_id)
    assert document is not None and document.status is DocumentStatus.READY


def test_upload_queues_accepted_documents(
    settings: Settings, sessions: sessionmaker[Session]
) -> None:
    service, worker = make_service(settings, sessions, ExtractionPipeline(settings.ingestion).run)
    document_id = upload_one(service, sessions)
    assert worker.submitted == [document_id]


def test_missing_model_fails_document_with_clear_reason(
    settings: Settings, sessions: sessionmaker[Session]
) -> None:
    from app.core.config import ChunkingConfig
    from app.services.chunking.chunker import DocumentChunker
    from app.services.models import ModelNotAvailableError
    from app.services.text.tokenization import Tokenizer

    def missing() -> Tokenizer:
        raise ModelNotAvailableError("Model 'x' is not downloaded.")

    real = ExtractionPipeline(settings.ingestion)
    service = DocumentService(
        sessions,
        FileStorage(settings.uploads_dir),
        real,
        settings.ingestion,
        DocumentChunker(missing, missing),  # type: ignore[arg-type]
        ChunkingConfig(),  # size_unit="tokens" needs the embedding model's tokenizer
        make_indexer(settings),
    )
    service.attach_worker(ManualWorker())  # type: ignore[arg-type]
    document_id = upload_one(service, sessions)
    service.process(document_id)
    with sessions() as session:
        document = session.get(Document, document_id)
        assert document is not None
        assert document.status is DocumentStatus.FAILED
        assert document.error_code == "model_not_available"
        assert document.chunk_count is None
