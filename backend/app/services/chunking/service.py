"""Chunk queries and side-effect-free previews over already extracted documents."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import ChunkingConfig
from app.core.errors import ConflictError, NotFoundError
from app.models.document import Chunk, Document, DocumentPage, DocumentStatus
from app.services.chunking.chunker import ChunkingResult, DocumentChunker
from app.services.chunking.comparison import ChunkingStats, chunking_stats
from app.services.chunking.document import DocumentView, PageInput


@dataclass(frozen=True)
class PreviewResult:
    result: ChunkingResult
    stats: ChunkingStats


class ChunkingService:
    def __init__(self, session_factory: sessionmaker[Session], chunker: DocumentChunker) -> None:
        self._sessions = session_factory
        self._chunker = chunker

    def list_chunks(self, document_id: str, *, offset: int, limit: int) -> tuple[list[Chunk], int]:
        with self._sessions() as session:
            if session.get(Document, document_id) is None:
                raise NotFoundError("Document not found.", details={"id": document_id})
            total = session.scalar(
                select(func.count(Chunk.id)).where(Chunk.document_id == document_id)
            )
            chunks = session.scalars(
                select(Chunk)
                .where(Chunk.document_id == document_id)
                .order_by(Chunk.ordinal)
                .offset(offset)
                .limit(limit)
            )
            return list(chunks), total or 0

    def preview(self, document_id: str, configs: Sequence[ChunkingConfig]) -> list[PreviewResult]:
        """Chunk a ready document with each config, without storing anything."""
        document = self._document_view(document_id)
        results: list[PreviewResult] = []
        for config in configs:
            result = self._chunker.chunk(document, config)
            stats = chunking_stats(result, document, self._chunker.tokenizer(config))
            results.append(PreviewResult(result, stats))
        return results

    def _document_view(self, document_id: str) -> DocumentView:
        with self._sessions() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError("Document not found.", details={"id": document_id})
            if document.status is not DocumentStatus.READY:
                raise ConflictError(
                    "Only processed documents can be chunked.",
                    details={"status": document.status.value},
                )
            pages = session.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id == document_id)
                .order_by(DocumentPage.ordinal)
            )
            return DocumentView(
                PageInput(page.page_number, page.char_start, page.text, page.blocks)
                for page in pages
            )
