"""Uploaded documents and their extracted pages."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.database.types import UTCDateTime, new_id, utcnow

if TYPE_CHECKING:
    from app.models.knowledge_base import KnowledgeBase


class DocumentFormat(enum.StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MARKDOWN = "markdown"


class DocumentStatus(enum.StrEnum):
    """Processing lifecycle: queued -> processing -> ready | failed."""

    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


def _enum_values(enum_cls: type[enum.StrEnum]) -> list[str]:
    return [member.value for member in enum_cls]


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        # The same file content can exist once per knowledge base.
        UniqueConstraint("knowledge_base_id", "sha256", name="uq_documents_kb_sha256"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    format: Mapped[DocumentFormat] = mapped_column(
        Enum(DocumentFormat, native_enum=False, length=16, values_callable=_enum_values)
    )
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    # Server-generated path relative to the uploads directory; never derived from user input.
    storage_key: Mapped[str] = mapped_column(String(255))

    status: Mapped[DocumentStatus] = mapped_column(
        Enum(DocumentStatus, native_enum=False, length=16, values_callable=_enum_values),
        default=DocumentStatus.QUEUED,
        index=True,
    )
    error_code: Mapped[str | None] = mapped_column(String(64), default=None)
    error_message: Mapped[str | None] = mapped_column(Text, default=None)

    title: Mapped[str | None] = mapped_column(String(500), default=None)
    page_count: Mapped[int | None] = mapped_column(Integer, default=None)
    char_count: Mapped[int | None] = mapped_column(Integer, default=None)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    processing_ms: Mapped[int | None] = mapped_column(Integer, default=None)
    chunk_count: Mapped[int | None] = mapped_column(Integer, default=None)
    # The exact ChunkingConfig (as JSON) the current chunks were built with.
    chunking_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    # Embedding model of the document's vectors in the vector store.
    embedding_model: Mapped[str | None] = mapped_column(String(200), default=None)
    # Per-stage timings and counters of the last successful processing run, e.g.
    # {"extract_ms": 120, "chunk_ms": 4, "embed_ms": 900, "index_ms": 30, "cache_hits": 3}.
    processing_stats: Mapped[dict[str, int] | None] = mapped_column(JSON, default=None)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)

    knowledge_base: Mapped[KnowledgeBase] = relationship(back_populates="documents")
    pages: Mapped[list[DocumentPage]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentPage.ordinal",
    )
    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Chunk.ordinal",
    )


class DocumentPage(Base):
    """One page of extracted, cleaned text.

    ``page_number`` is the physical page (1-based) for paginated formats (PDF). It is ``None`` for
    formats without reliable pagination (DOCX, TXT, Markdown): those are stored as one segment and
    cited by section heading, so page numbers are never invented.

    ``blocks`` describes the structure of ``text`` as character ranges:
    ``[{"kind": "heading", "level": 1, "start": 0, "end": 12}, ...]``.
    """

    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("document_id", "ordinal", name="uq_document_pages_ordinal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    page_number: Mapped[int | None] = mapped_column(Integer, default=None)
    # Offset of this page's text within the whole document text (pages joined by "\n\n").
    char_start: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)

    document: Mapped[Document] = relationship(back_populates="pages")


class Chunk(Base):
    """A retrievable unit of a document.

    ``text == document_text[char_start:char_end]``, where the document text is its pages joined
    by "\n\n" (the same offsets as ``DocumentPage.char_start``). ``page_start``/``page_end``
    are physical page numbers (``None`` for unpaginated formats); ``section_path`` lists the
    enclosing headings, outermost first.
    """

    __tablename__ = "chunks"
    __table_args__ = (UniqueConstraint("document_id", "ordinal", name="uq_chunks_ordinal"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    # Denormalised so retrieval can filter by knowledge base without a join.
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer)
    page_start: Mapped[int | None] = mapped_column(Integer, default=None)
    page_end: Mapped[int | None] = mapped_column(Integer, default=None)
    section_path: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Every section the chunk's content comes from (usually just ``section_path``).
    section_paths: Mapped[list[list[str]]] = mapped_column(JSON, default=list)

    document: Mapped[Document] = relationship(back_populates="chunks")
