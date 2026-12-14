"""Document lifecycle: upload, background processing, reprocessing and deletion."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import IngestionSettings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.database.types import new_id, utcnow
from app.models.document import Document, DocumentFormat, DocumentPage, DocumentStatus
from app.models.knowledge_base import KnowledgeBase
from app.services.ingestion.errors import (
    DuplicateDocumentError,
    ExtractionError,
    FileRejectedError,
)
from app.services.ingestion.pipeline import ExtractionPipeline
from app.services.ingestion.storage import FileStorage, StagedFile
from app.services.ingestion.validation import (
    FileValidator,
    format_for_filename,
    sanitize_filename,
)
from app.services.ingestion.worker import IngestionWorker

logger = get_logger(__name__)


class TooManyFilesError(AppError):
    status_code = 413
    code = "too_many_files"


@dataclass(frozen=True)
class IncomingFile:
    filename: str | None
    stream: BinaryIO


@dataclass(frozen=True)
class Rejection:
    filename: str
    code: str
    message: str


@dataclass
class UploadResult:
    accepted: list[Document] = field(default_factory=list)
    rejected: list[Rejection] = field(default_factory=list)


class DocumentService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        storage: FileStorage,
        pipeline: ExtractionPipeline,
        settings: IngestionSettings,
    ) -> None:
        self._sessions = session_factory
        self._storage = storage
        self._pipeline = pipeline
        self._settings = settings
        self._validator = FileValidator(settings)
        self._worker: IngestionWorker | None = None

    def attach_worker(self, worker: IngestionWorker) -> None:
        """Connect the worker that processes submitted documents (set up by the app)."""
        self._worker = worker

    # --- upload -------------------------------------------------------------------------------

    def upload(self, knowledge_base_id: str, files: Sequence[IncomingFile]) -> UploadResult:
        """Validate and store each file; valid ones are queued for processing.

        Files are handled independently: one invalid file does not reject the others.
        """
        if len(files) > self._settings.max_files_per_upload:
            raise TooManyFilesError(
                f"At most {self._settings.max_files_per_upload} files can be uploaded at once."
            )
        with self._sessions() as session:
            if session.get(KnowledgeBase, knowledge_base_id) is None:
                raise NotFoundError("Knowledge base not found.", details={"id": knowledge_base_id})

        result = UploadResult()
        for incoming in files:
            filename = sanitize_filename(incoming.filename)
            try:
                result.accepted.append(self._store(knowledge_base_id, filename, incoming.stream))
            except FileRejectedError as exc:
                result.rejected.append(Rejection(filename, exc.code, exc.message))
                logger.info("document.rejected", filename=filename, reason=exc.code)

        for document in result.accepted:
            self._submit(document.id)
        return result

    def _store(self, knowledge_base_id: str, filename: str, stream: BinaryIO) -> Document:
        doc_format = format_for_filename(filename)  # cheap check before reading the stream
        staged = self._storage.stage(stream, max_bytes=self._settings.max_upload_bytes)
        committed_key: str | None = None
        try:
            self._validator.validate(staged.path, filename)
            with self._sessions() as session:
                self._ensure_not_duplicate(session, knowledge_base_id, staged)
                document_id = new_id()
                key = FileStorage.make_key(
                    knowledge_base_id, document_id, Path(filename).suffix or ".bin"
                )
                document = Document(
                    id=document_id,
                    knowledge_base_id=knowledge_base_id,
                    filename=filename,
                    format=doc_format,
                    size_bytes=staged.size_bytes,
                    sha256=staged.sha256,
                    storage_key=key,
                    status=DocumentStatus.QUEUED,
                    warnings=[],
                )
                self._storage.commit(staged, key)
                committed_key = key
                session.add(document)
                try:
                    session.commit()
                except IntegrityError:
                    # A concurrent upload of the same content won the unique constraint.
                    raise DuplicateDocumentError(
                        "This file is already in the knowledge base."
                    ) from None
        except BaseException:
            self._storage.discard(staged)
            if committed_key is not None:
                self._storage.delete(committed_key)
            raise
        logger.info(
            "document.uploaded",
            document_id=document.id,
            format=doc_format.value,
            size_bytes=staged.size_bytes,
        )
        return document

    @staticmethod
    def _ensure_not_duplicate(session: Session, knowledge_base_id: str, staged: StagedFile) -> None:
        existing = session.scalar(
            select(Document.id).where(
                Document.knowledge_base_id == knowledge_base_id,
                Document.sha256 == staged.sha256,
            )
        )
        if existing is not None:
            raise DuplicateDocumentError(
                "This file is already in the knowledge base.", details={"document_id": existing}
            )

    # --- queries ------------------------------------------------------------------------------

    def list_documents(
        self, knowledge_base_id: str, status: DocumentStatus | None = None
    ) -> list[Document]:
        with self._sessions() as session:
            if session.get(KnowledgeBase, knowledge_base_id) is None:
                raise NotFoundError("Knowledge base not found.", details={"id": knowledge_base_id})
            query = select(Document).where(Document.knowledge_base_id == knowledge_base_id)
            if status is not None:
                query = query.where(Document.status == status)
            return list(session.scalars(query.order_by(Document.created_at, Document.id)))

    def get(self, document_id: str) -> Document:
        with self._sessions() as session:
            return self._load(session, document_id)

    def pages(self, document_id: str, *, offset: int, limit: int) -> tuple[list[DocumentPage], int]:
        with self._sessions() as session:
            self._load(session, document_id)
            total = session.scalar(
                select(func.count(DocumentPage.id)).where(DocumentPage.document_id == document_id)
            )
            pages = session.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id == document_id)
                .order_by(DocumentPage.ordinal)
                .offset(offset)
                .limit(limit)
            )
            return list(pages), total or 0

    # --- lifecycle ----------------------------------------------------------------------------

    def reprocess(self, document_id: str) -> Document:
        """Queue a document for processing again (e.g. after a failure or a pipeline change)."""
        with self._sessions() as session:
            document = self._load(session, document_id)
            if document.status in (DocumentStatus.QUEUED, DocumentStatus.PROCESSING):
                raise ConflictError(
                    f"The document is already {document.status.value}.",
                    details={"status": document.status.value},
                )
            document.status = DocumentStatus.QUEUED
            document.error_code = None
            document.error_message = None
            session.commit()
        self._submit(document_id)
        logger.info("document.reprocess_requested", document_id=document_id)
        return document

    def delete(self, document_id: str) -> None:
        with self._sessions() as session:
            document = self._load(session, document_id)
            key = document.storage_key
            session.delete(document)
            session.commit()
        self._storage.delete(key)
        logger.info("document.deleted", document_id=document_id)

    def recover_pending(self) -> int:
        """Re-queue documents left queued or interrupted mid-processing by a shutdown."""
        with self._sessions() as session:
            session.execute(
                update(Document)
                .where(Document.status == DocumentStatus.PROCESSING)
                .values(status=DocumentStatus.QUEUED, updated_at=utcnow())
            )
            session.commit()
            pending = list(
                session.scalars(
                    select(Document.id)
                    .where(Document.status == DocumentStatus.QUEUED)
                    .order_by(Document.created_at)
                )
            )
        for document_id in pending:
            self._submit(document_id)
        if pending:
            logger.info("ingestion.recovered_pending", count=len(pending))
        return len(pending)

    # --- processing (runs on worker threads) --------------------------------------------------

    def process(self, document_id: str) -> None:
        """Extract a queued document and store its pages. Failures are recorded on it."""
        claimed = self._claim(document_id)
        if claimed is None:
            return
        storage_key, doc_format = claimed
        log = logger.bind(document_id=document_id)
        started = time.perf_counter()
        try:
            extracted = self._pipeline.run(self._storage.path_for(storage_key), doc_format)
        except ExtractionError as exc:
            self._fail(document_id, exc.code, exc.message)
            log.info("document.processing_failed", reason=exc.code)
            return
        except Exception:
            log.exception("document.processing_crashed")
            self._fail(
                document_id, "internal_error", "An unexpected error occurred while processing."
            )
            return
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        with self._sessions() as session:
            document = session.get(Document, document_id)
            if document is None or document.status is not DocumentStatus.PROCESSING:
                log.info("document.processing_discarded", reason="deleted_or_changed")
                return
            session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
            session.add_all(
                DocumentPage(
                    document_id=document_id,
                    ordinal=page.ordinal,
                    page_number=page.number,
                    char_start=page.char_start,
                    text=page.text,
                    blocks=[block.to_json() for block in page.blocks],
                )
                for page in extracted.pages
            )
            document.status = DocumentStatus.READY
            document.title = extracted.title
            document.page_count = len(extracted.pages)
            document.char_count = extracted.char_count
            document.warnings = extracted.warnings
            document.processing_ms = elapsed_ms
            document.processed_at = utcnow()
            session.commit()
        log.info(
            "document.processed",
            pages=len(extracted.pages),
            chars=extracted.char_count,
            processing_ms=elapsed_ms,
        )

    def _claim(self, document_id: str) -> tuple[str, DocumentFormat] | None:
        """Atomically move ``queued`` -> ``processing``; ``None`` if someone else has it."""
        with self._sessions() as session:
            claimed = session.execute(
                update(Document)
                .where(Document.id == document_id, Document.status == DocumentStatus.QUEUED)
                .values(status=DocumentStatus.PROCESSING, updated_at=utcnow())
            )
            session.commit()
            if getattr(claimed, "rowcount", 0) != 1:
                return None
            document = self._load(session, document_id)
            return document.storage_key, document.format

    def _fail(self, document_id: str, code: str, message: str) -> None:
        with self._sessions() as session:
            document = session.get(Document, document_id)
            if document is None:
                return
            document.status = DocumentStatus.FAILED
            document.error_code = code
            document.error_message = message
            document.processed_at = utcnow()
            session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
            session.commit()

    def _submit(self, document_id: str) -> None:
        if self._worker is None:
            raise RuntimeError("DocumentService has no worker attached")
        self._worker.submit(document_id)

    @staticmethod
    def _load(session: Session, document_id: str) -> Document:
        document = session.get(Document, document_id)
        if document is None:
            raise NotFoundError("Document not found.", details={"id": document_id})
        return document
