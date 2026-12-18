"""Document lifecycle: upload, background processing, reprocessing and deletion."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, TypeVar

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import ChunkingConfig, IngestionSettings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.database.types import new_id, utcnow
from app.models.document import Chunk, Document, DocumentFormat, DocumentPage, DocumentStatus
from app.models.knowledge_base import KnowledgeBase
from app.services.chunking.chunker import DocumentChunker
from app.services.chunking.document import DocumentView
from app.services.indexing import INDEX_VERSION, ChunkIndexer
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
from app.services.knowledge_bases import stale_document_ids
from app.services.observability.tracing import NULL_TRACER, Tracer
from app.services.vectorstore.qdrant import ChunkPoint

logger = get_logger(__name__)


def effective_chunking(stored: dict[str, object] | None, default: ChunkingConfig) -> ChunkingConfig:
    """A knowledge base's chunking config, or the server default when it has none."""
    return ChunkingConfig.model_validate(stored) if stored is not None else default


T = TypeVar("T")


class _StageTimer:
    """Wall-clock milliseconds per processing stage."""

    def __init__(self) -> None:
        self.stages: dict[str, int] = {}
        self._started = time.perf_counter()

    def run(self, stage: str, step: Callable[[], T]) -> T:
        started = time.perf_counter()
        try:
            return step()
        finally:
            self.stages[stage] = int((time.perf_counter() - started) * 1000)

    @property
    def total_ms(self) -> int:
        return int((time.perf_counter() - self._started) * 1000)


@dataclass(frozen=True)
class _Claimed:
    storage_key: str
    format: DocumentFormat
    knowledge_base_id: str
    chunking: ChunkingConfig
    size_bytes: int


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
        chunker: DocumentChunker,
        default_chunking: ChunkingConfig,
        indexer: ChunkIndexer,
        *,
        tracer: Tracer = NULL_TRACER,
    ) -> None:
        self._tracer = tracer
        self._sessions = session_factory
        self._storage = storage
        self._pipeline = pipeline
        self._settings = settings
        self._chunker = chunker
        self._default_chunking = default_chunking
        self._indexer = indexer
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

    def reprocess_knowledge_base(self, knowledge_base_id: str, *, only_stale: bool) -> list[str]:
        """Queue a knowledge base's documents for processing again.

        With ``only_stale``, only ready documents chunked with settings other than the knowledge
        base's current ones; otherwise every document that is not already queued or processing.
        Returns the queued document ids.
        """
        with self._sessions() as session:
            knowledge_base = session.get(KnowledgeBase, knowledge_base_id)
            if knowledge_base is None:
                raise NotFoundError("Knowledge base not found.", details={"id": knowledge_base_id})
            if only_stale:
                chunking = effective_chunking(
                    knowledge_base.chunking_config, self._default_chunking
                )
                candidates = stale_document_ids(
                    session, knowledge_base_id, chunking, self._indexer.model_name
                )
            else:
                candidates = list(
                    session.scalars(
                        select(Document.id).where(Document.knowledge_base_id == knowledge_base_id)
                    )
                )
            queued = session.execute(
                update(Document)
                .where(
                    Document.id.in_(candidates),
                    Document.status.in_([DocumentStatus.READY, DocumentStatus.FAILED]),
                )
                .values(
                    status=DocumentStatus.QUEUED,
                    error_code=None,
                    error_message=None,
                    updated_at=utcnow(),
                )
                .returning(Document.id)
            )
            document_ids = list(queued.scalars())
            session.commit()
        for document_id in document_ids:
            self._submit(document_id)
        logger.info(
            "knowledge_base.reprocess_requested",
            knowledge_base_id=knowledge_base_id,
            documents=len(document_ids),
            only_stale=only_stale,
        )
        return document_ids

    def delete(self, document_id: str) -> None:
        with self._sessions() as session:
            document = self._load(session, document_id)
            key = document.storage_key
            session.delete(document)
            session.commit()
        self._storage.delete(key)
        self._remove_vectors(document_id, keep=[])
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
        """Extract, chunk and embed a queued document, then publish it.

        Expensive work (extraction, chunking, embedding) happens before anything is written.
        Publishing then keeps the database and the vector index consistent for readers:

        1. upsert the new vectors (new chunk ids; unknown to the database, so not yet visible);
        2. replace pages and chunks and mark the document ready, in one database transaction;
        3. delete the document's previous vectors.

        Search joins vector hits to database chunks, so at every moment exactly one generation
        of the document is visible. A crash between steps leaves only orphan vectors, which
        searches ignore and the next processing run removes. Failures are recorded on the
        document.
        """
        claimed = self._claim(document_id)
        if claimed is None:
            return
        log = logger.bind(document_id=document_id)
        timer = _StageTimer()
        trace = self._tracer.start(
            "document", knowledge_base_id=claimed.knowledge_base_id, subject_id=document_id
        )
        trace.set(
            format=claimed.format.value,
            size_bytes=claimed.size_bytes,
            chunking={
                "strategy": claimed.chunking.strategy,
                "chunk_size": claimed.chunking.chunk_size,
                "chunk_overlap": claimed.chunking.chunk_overlap,
                "size_unit": claimed.chunking.size_unit,
            },
            models={"embedding": self._indexer.model_name},
        )

        def record(status: str, error: str | None = None) -> None:
            for stage, ms in timer.stages.items():
                trace.stage(stage.removesuffix("_ms"), ms)
            trace.finish(status, error=error)

        try:
            extracted = timer.run(
                "extract_ms",
                lambda: self._pipeline.run(
                    self._storage.path_for(claimed.storage_key), claimed.format
                ),
            )
            chunked = timer.run(
                "chunk_ms",
                lambda: self._chunker.chunk(
                    DocumentView.from_extracted(extracted), claimed.chunking
                ),
            )
            embedded = timer.run(
                "embed_ms", lambda: self._indexer.embed_chunks(chunked.chunks, extracted.title)
            )
            chunk_ids = [new_id() for _ in chunked.chunks]
            timer.run(
                "index_ms",
                lambda: self._indexer.store.upsert(
                    [
                        ChunkPoint(chunk_id, document_id, claimed.knowledge_base_id, vector)
                        for chunk_id, vector in zip(chunk_ids, embedded.vectors, strict=True)
                    ]
                ),
            )
        except (ExtractionError, AppError) as exc:
            self._fail(document_id, exc.code, exc.message)
            log.info("document.processing_failed", reason=exc.code)
            record("failed", f"{exc.code}: {exc.message}")
            return
        except Exception as exc:
            log.exception("document.processing_crashed")
            self._fail(
                document_id, "internal_error", "An unexpected error occurred while processing."
            )
            record("failed", f"internal_error: {type(exc).__name__}")
            return

        stats = timer.stages | {
            "index_version": INDEX_VERSION,
            "chunks": len(chunked.chunks),
            "embedding_cache_hits": embedded.cache_hits,
            "embedding_cache_misses": embedded.cache_misses,
        }
        with self._sessions() as session:
            document = session.get(Document, document_id)
            if document is None or document.status is not DocumentStatus.PROCESSING:
                log.info("document.processing_discarded", reason="deleted_or_changed")
                self._remove_vectors(document_id, keep=[] if document is None else None)
                record("discarded")
                return
            session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
            session.execute(delete(Chunk).where(Chunk.document_id == document_id))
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
            session.add_all(
                Chunk(
                    id=chunk_id,
                    document_id=document_id,
                    knowledge_base_id=document.knowledge_base_id,
                    ordinal=chunk.index,
                    char_start=chunk.start,
                    char_end=chunk.end,
                    text=chunk.text,
                    token_count=chunk.token_count,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    section_path=list(chunk.section_path),
                    section_paths=[list(path) for path in chunk.section_paths],
                )
                for chunk_id, chunk in zip(chunk_ids, chunked.chunks, strict=True)
            )
            document.status = DocumentStatus.READY
            document.chunk_count = len(chunked.chunks)
            document.chunking_config = claimed.chunking.model_dump()
            document.embedding_model = self._indexer.model_name
            document.processing_stats = stats
            document.title = extracted.title
            document.page_count = len(extracted.pages)
            document.char_count = extracted.char_count
            document.warnings = extracted.warnings
            document.processing_ms = timer.total_ms
            document.processed_at = utcnow()
            session.commit()
        self._remove_vectors(document_id, keep=chunk_ids)
        trace.set(
            pages=len(extracted.pages),
            chars=extracted.char_count,
            chunks=len(chunked.chunks),
            embedding_cache_hits=embedded.cache_hits,
            embedding_cache_misses=embedded.cache_misses,
        )
        record("ok")
        log.info(
            "document.processed",
            pages=len(extracted.pages),
            chars=extracted.char_count,
            strategy=claimed.chunking.strategy,
            processing_ms=timer.total_ms,
            **stats,
        )

    def _remove_vectors(self, document_id: str, keep: list[str] | None) -> None:
        """Delete the document's vectors except ``keep``; ``None`` keeps the database's chunks.

        Best effort: a failure leaves orphan vectors, which search ignores, and is logged.
        """
        try:
            if keep is None:
                with self._sessions() as session:
                    keep = list(
                        session.scalars(select(Chunk.id).where(Chunk.document_id == document_id))
                    )
            self._indexer.store.delete_document_except(document_id, keep)
        except AppError as exc:
            logger.warning("vector_store.cleanup_failed", document_id=document_id, reason=exc.code)

    def _claim(self, document_id: str) -> _Claimed | None:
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
            return _Claimed(
                storage_key=document.storage_key,
                format=document.format,
                knowledge_base_id=document.knowledge_base_id,
                chunking=effective_chunking(
                    document.knowledge_base.chunking_config, self._default_chunking
                ),
                size_bytes=document.size_bytes,
            )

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
            session.execute(delete(Chunk).where(Chunk.document_id == document_id))
            document.chunk_count = None
            document.chunking_config = None
            document.embedding_model = None
            document.processing_stats = None
            session.commit()
        self._remove_vectors(document_id, keep=[])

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
