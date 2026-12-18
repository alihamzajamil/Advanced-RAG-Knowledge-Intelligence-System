"""Chunk listing, preview and comparison API schemas."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import ChunkingConfig
from app.services.chunking.base import Chunk as ChunkData
from app.services.chunking.comparison import ChunkingStats, SizeStats


class ChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    ordinal: int
    char_start: int = Field(description="Offset in the document text (pages joined by blank line).")
    char_end: int
    text: str
    token_count: int
    page_start: int | None = Field(description="Physical first page (PDF); null if unpaginated.")
    page_end: int | None
    section_path: list[str] = Field(description="Enclosing headings, outermost first.")
    section_paths: list[list[str]] = Field(
        description="Every section the chunk draws from (more than one if it spans sections)."
    )


class ChunkList(BaseModel):
    items: list[ChunkRead]
    total: int
    offset: int
    limit: int


class PreviewChunk(BaseModel):
    ordinal: int
    char_start: int
    char_end: int
    text: str
    token_count: int
    page_start: int | None
    page_end: int | None
    section_path: list[str]
    section_paths: list[list[str]]

    @classmethod
    def from_chunk(cls, chunk: ChunkData) -> PreviewChunk:
        return cls(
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


class SizeStatsRead(BaseModel):
    min: int
    max: int
    mean: float
    median: float
    p90: float
    stdev: float

    @classmethod
    def from_stats(cls, stats: SizeStats) -> SizeStatsRead:
        return cls(**vars(stats))


class ChunkingStatsRead(BaseModel):
    chunk_count: int
    tokens: SizeStatsRead
    below_min_count: int
    above_max_count: int
    coverage: float = Field(description="Share of non-whitespace text inside some chunk (1.0).")
    redundancy: float = Field(description="Extra tokens from overlap: 0.1 = 10% duplicated.")
    sentence_boundary_rate: float = Field(description="Share of cuts at a sentence end.")
    block_boundary_rate: float = Field(description="Share of cuts at a block end.")
    multi_section_count: int = Field(description="Chunks mixing content of several sections.")
    multi_page_count: int = Field(description="Chunks spanning a page break.")
    elapsed_ms: float

    @classmethod
    def from_stats(cls, stats: ChunkingStats) -> ChunkingStatsRead:
        values = vars(stats) | {"tokens": SizeStatsRead.from_stats(stats.tokens)}
        return cls(**values)


class PreviewRequest(BaseModel):
    config: ChunkingConfig
    max_chunks: int = Field(default=50, ge=0, le=500, description="Chunks returned (0 = none).")


class PreviewResponse(BaseModel):
    config: ChunkingConfig
    tokenizer: str
    total_tokens: int
    stats: ChunkingStatsRead
    chunks: list[PreviewChunk]


class CompareRequest(BaseModel):
    configs: list[ChunkingConfig] = Field(min_length=1, max_length=6)


class CompareItem(BaseModel):
    config: ChunkingConfig
    tokenizer: str
    stats: ChunkingStatsRead


class CompareResponse(BaseModel):
    document_id: str
    total_tokens: int
    results: list[CompareItem]
