"""Knowledge base and document API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.config import ChunkingConfig
from app.models.document import DocumentFormat, DocumentStatus

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class KnowledgeBaseCreate(BaseModel):
    name: Name
    description: Description = ""
    chunking: ChunkingConfig | None = Field(
        default=None, description="Chunking settings; omit to use the server default."
    )


class KnowledgeBaseUpdate(BaseModel):
    name: Name | None = None
    description: Description | None = None
    chunking: ChunkingConfig | None = Field(
        default=None,
        description=(
            "New chunking settings; `null` reverts to the server default. Existing documents "
            "keep their chunks and are reported as stale until the knowledge base is reprocessed."
        ),
    )


class KnowledgeBaseRead(BaseModel):
    id: str
    name: str
    description: str
    document_count: int
    chunking: ChunkingConfig = Field(description="Effective chunking settings.")
    chunking_is_default: bool
    stale_document_count: int = Field(
        description="Ready documents built with other chunking settings or embedding model."
    )
    embedding_model: str
    indexed_chunk_count: int | None = Field(
        description="Vectors in the index for this knowledge base (null if unavailable)."
    )
    created_at: datetime
    updated_at: datetime


class ReprocessResponse(BaseModel):
    queued_document_ids: list[str]


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    knowledge_base_id: str
    filename: str
    format: DocumentFormat
    size_bytes: int
    sha256: str
    status: DocumentStatus
    error_code: str | None
    error_message: str | None
    title: str | None
    page_count: int | None
    char_count: int | None
    warnings: list[str]
    processing_ms: int | None
    chunk_count: int | None
    chunking_config: ChunkingConfig | None = Field(
        description="Settings the document's current chunks were built with."
    )
    embedding_model: str | None
    processing_stats: dict[str, int] | None = Field(
        description="Last run: milliseconds per stage (extract, chunk, embed, index) and counts."
    )
    created_at: datetime = Field(description="Upload timestamp (UTC).")
    updated_at: datetime
    processed_at: datetime | None


class RejectedFile(BaseModel):
    filename: str
    code: str
    message: str


class UploadResponse(BaseModel):
    documents: list[DocumentRead]
    rejected: list[RejectedFile]


class BlockRead(BaseModel):
    kind: str
    start: int
    end: int
    level: int | None = None


class PageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ordinal: int
    page_number: int | None = Field(
        description="Physical page number (PDF). Null for formats without reliable pagination."
    )
    char_start: int
    text: str
    blocks: list[BlockRead]


class PageList(BaseModel):
    items: list[PageRead]
    total: int
    offset: int
    limit: int
