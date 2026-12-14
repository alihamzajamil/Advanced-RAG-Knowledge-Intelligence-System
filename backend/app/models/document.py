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
