"""Search API schemas."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.core.config import RetrievalMode

Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class SearchRequest(BaseModel):
    query: Query
    top_k: int = Field(default=10, ge=1, le=50)
    mode: RetrievalMode | None = Field(
        default=None,
        description="dense (embeddings), keyword (BM25) or hybrid (both, fused with RRF). "
        "Default: server setting (hybrid).",
    )
    rerank: bool | None = Field(
        default=None, description="Reorder the top candidates with the cross-encoder."
    )
    document_ids: list[str] | None = Field(
        default=None, max_length=100, description="Restrict the search to these documents."
    )


class SearchHitRead(BaseModel):
    rank: int
    score: float = Field(
        description="The score the order is based on: rerank (0-1) if reranked, else the RRF "
        "score (hybrid), cosine similarity (dense) or BM25 (keyword)."
    )
    dense_score: float | None = Field(description="Cosine similarity, if found by dense search.")
    dense_rank: int | None
    keyword_score: float | None = Field(description="BM25 score, if found by keyword search.")
    keyword_rank: int | None
    fusion_score: float | None = Field(description="Reciprocal Rank Fusion score (hybrid).")
    rerank_score: float | None = Field(description="Cross-encoder relevance, 0-1.")
    pre_rerank_rank: int | None = Field(
        description="Position before reranking (fused order in hybrid mode); compare with rank."
    )
    chunk_id: str
    document_id: str
    filename: str
    title: str | None
    text: str
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    section_path: list[str]
    section_paths: list[list[str]]


class SearchResponse(BaseModel):
    query: str
    mode: RetrievalMode
    reranked: bool
    embedding_model: str | None
    reranker_model: str | None
    candidates: dict[str, int] = Field(description="Candidates per stage (after resolving).")
    timings_ms: dict[str, float]
    hits: list[SearchHitRead]
