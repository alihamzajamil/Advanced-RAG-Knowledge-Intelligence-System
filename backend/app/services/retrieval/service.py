"""Retrieval pipeline: dense and/or keyword candidates, RRF fusion, cross-encoder reranking.

    query ─┬─ dense: embed query → Qdrant (cosine) ──┐
           └─ keyword: FTS5 BM25 ───────────────────┴─ resolve in DB → fuse (RRF) → rerank → top_k

Candidates are resolved against the database before fusion: only chunks that exist and belong to
a ready document take part (orphan vectors from an interrupted write never surface). Each hit
keeps every component score and rank, so results can be explained and evaluated.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import RetrievalMode, RetrievalSettings
from app.core.errors import NotFoundError
from app.models.document import Chunk, Document, DocumentStatus
from app.models.knowledge_base import KnowledgeBase
from app.services.chunking.base import Chunk as ChunkData
from app.services.indexing import ChunkIndexer, embedding_input
from app.services.observability.tracing import NULL_TRACER, Tracer
from app.services.reranking.cross_encoder import Reranker
from app.services.retrieval.fusion import reciprocal_rank_fusion
from app.services.retrieval.keyword import KeywordIndex

# Extra dense candidates fetched so that hits dropped by the database join (orphan vectors,
# documents being deleted) rarely shrink the candidate list.
_ORPHAN_MARGIN = 10


@dataclass
class RetrievedChunk:
    chunk: Chunk
    document: Document
    rank: int = 0
    score: float = 0.0  # what the order is based on: rerank, RRF, cosine or BM25 score
    dense_score: float | None = None
    dense_rank: int | None = None
    keyword_score: float | None = None
    keyword_rank: int | None = None
    fusion_score: float | None = None
    rerank_score: float | None = None
    # Position in the fused (or single-retriever) order before reranking; compare with ``rank``.
    pre_rerank_rank: int | None = None


@dataclass
class RetrievalResult:
    hits: list[RetrievedChunk]
    mode: RetrievalMode
    reranked: bool
    embedding_model: str | None
    reranker_model: str | None
    timings_ms: dict[str, float] = field(default_factory=dict)
    candidates: dict[str, int] = field(default_factory=dict)


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


class RetrievalService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        indexer: ChunkIndexer,
        keyword_index: KeywordIndex,
        reranker: Callable[[], Reranker],
        settings: RetrievalSettings,
        *,
        contextual_headers: bool,
        tracer: Tracer = NULL_TRACER,
    ) -> None:
        self._tracer = tracer
        self._sessions = session_factory
        self._indexer = indexer
        self._keyword = keyword_index
        self._reranker_factory = reranker
        self._reranker: Reranker | None = None
        self._settings = settings
        self._contextual_headers = contextual_headers

    @property
    def reranker(self) -> Reranker:
        if self._reranker is None:
            self._reranker = self._reranker_factory()
        return self._reranker

    def search(
        self,
        knowledge_base_id: str,
        query: str,
        *,
        top_k: int,
        mode: RetrievalMode | None = None,
        rerank: bool | None = None,
        document_ids: Sequence[str] | None = None,
    ) -> RetrievalResult:
        """:meth:`retrieve` for the search API, recorded as a "search" trace. (Retrieval inside
        an answer is part of the answer's trace instead.)"""
        trace = self._tracer.start("search", knowledge_base_id=knowledge_base_id)
        trace.set(question=self._tracer.question(query), top_k=top_k)
        try:
            result = self.retrieve(
                [knowledge_base_id],
                query,
                top_k=top_k,
                mode=mode,
                rerank=rerank,
                document_ids=document_ids,
            )
        except BaseException as exc:
            trace.finish("failed", error=exc)
            raise
        trace.stages_from(result.timings_ms)
        scores = [h.rerank_score for h in result.hits if h.rerank_score is not None]
        trace.set(
            mode=result.mode,
            reranked=result.reranked,
            candidates=result.candidates,
            retrieved_chunks=len(result.hits),
            top_rerank_score=max(scores) if scores else None,
            models={"embedding": result.embedding_model, "reranker": result.reranker_model},
        )
        trace.finish("ok")
        return result

    def retrieve(
        self,
        knowledge_base_ids: Sequence[str],
        query: str,
        *,
        top_k: int,
        mode: RetrievalMode | None = None,
        rerank: bool | None = None,
        document_ids: Sequence[str] | None = None,
    ) -> RetrievalResult:
        mode = mode or self._settings.mode
        rerank = self._settings.rerank if rerank is None else rerank
        self._ensure_knowledge_bases(knowledge_base_ids)
        timings: dict[str, float] = {}
        limit = max(self._settings.candidates, top_k)

        dense: list[tuple[str, float]] = []
        if mode in ("dense", "hybrid"):
            start = time.perf_counter()
            vector = self._indexer.embedder.embed([query], kind="query")[0]
            timings["embed_query"] = _ms(start)
            start = time.perf_counter()
            dense = [
                (hit.chunk_id, hit.score)
                for hit in self._indexer.store.search(
                    vector,
                    knowledge_base_ids=knowledge_base_ids,
                    document_ids=document_ids,
                    limit=limit + _ORPHAN_MARGIN,
                )
            ]
            timings["dense_search"] = _ms(start)

        keyword: list[tuple[str, float]] = []
        if mode in ("keyword", "hybrid"):
            start = time.perf_counter()
            keyword = [
                (hit.chunk_id, hit.score)
                for hit in self._keyword.search(
                    query,
                    knowledge_base_ids=knowledge_base_ids,
                    document_ids=document_ids,
                    limit=limit,
                )
            ]
            timings["keyword_search"] = _ms(start)

        start = time.perf_counter()
        resolved = self._resolve({chunk_id for chunk_id, _ in dense + keyword})
        dense = [(c, s) for c, s in dense if c in resolved][:limit]
        keyword = [(c, s) for c, s in keyword if c in resolved]
        timings["resolve"] = _ms(start)

        candidates = self._fuse(mode, dense, keyword, resolved)
        for position, item in enumerate(candidates, start=1):
            item.pre_rerank_rank = position
        counts = {"dense": len(dense), "keyword": len(keyword), "fused": len(candidates)}

        reranker_model: str | None = None
        if rerank and candidates:
            window = candidates[: max(top_k, self._settings.rerank_candidates)]
            start = time.perf_counter()
            reranker = self.reranker
            scores = reranker.score(query, [self._passage(item) for item in window])
            timings["rerank"] = _ms(start)
            reranker_model = reranker.model_name
            for item, value in zip(window, scores, strict=True):
                item.rerank_score = value
                item.score = value
            # Stable sort: equal reranker scores keep the fused order.
            candidates = sorted(window, key=lambda item: -(item.rerank_score or 0.0))
            counts["reranked"] = len(window)

        hits = candidates[:top_k]
        for rank, item in enumerate(hits, start=1):
            item.rank = rank
        return RetrievalResult(
            hits=hits,
            mode=mode,
            reranked=reranker_model is not None,
            embedding_model=self._indexer.model_name if mode != "keyword" else None,
            reranker_model=reranker_model,
            timings_ms=timings,
            candidates=counts,
        )

    def _fuse(
        self,
        mode: RetrievalMode,
        dense: list[tuple[str, float]],
        keyword: list[tuple[str, float]],
        resolved: dict[str, tuple[Chunk, Document]],
    ) -> list[RetrievedChunk]:
        items: dict[str, RetrievedChunk] = {}

        def item(chunk_id: str) -> RetrievedChunk:
            if chunk_id not in items:
                items[chunk_id] = RetrievedChunk(*resolved[chunk_id])
            return items[chunk_id]

        for position, (chunk_id, score) in enumerate(dense, start=1):
            entry = item(chunk_id)
            entry.dense_score, entry.dense_rank = score, position
        for position, (chunk_id, score) in enumerate(keyword, start=1):
            entry = item(chunk_id)
            entry.keyword_score, entry.keyword_rank = score, position

        if mode == "dense":
            ordered = [items[chunk_id] for chunk_id, _ in dense]
            for entry in ordered:
                entry.score = entry.dense_score or 0.0
            return ordered
        if mode == "keyword":
            ordered = [items[chunk_id] for chunk_id, _ in keyword]
            for entry in ordered:
                entry.score = entry.keyword_score or 0.0
            return ordered

        fused = reciprocal_rank_fusion(
            {"dense": [c for c, _ in dense], "keyword": [c for c, _ in keyword]},
            k=self._settings.rrf_k,
            weights={
                "dense": self._settings.dense_weight,
                "keyword": self._settings.keyword_weight,
            },
        )
        ordered = []
        for fused_item in fused:
            entry = items[fused_item.item_id]
            entry.fusion_score = entry.score = fused_item.score
            ordered.append(entry)
        return ordered

    def _passage(self, item: RetrievedChunk) -> str:
        """Reranker input: the same contextual text the chunk was embedded with."""
        chunk = item.chunk
        data = ChunkData(
            index=chunk.ordinal,
            start=chunk.char_start,
            end=chunk.char_end,
            text=chunk.text,
            token_count=chunk.token_count,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            section_path=tuple(chunk.section_path),
            section_paths=tuple(tuple(path) for path in chunk.section_paths),
        )
        return embedding_input(data, item.document.title, contextual=self._contextual_headers)

    def _resolve(self, chunk_ids: set[str]) -> dict[str, tuple[Chunk, Document]]:
        """Chunks that exist in the database and belong to a ready document."""
        if not chunk_ids:
            return {}
        found: dict[str, tuple[Chunk, Document]] = {}
        ordered = sorted(chunk_ids)
        with self._sessions() as session:
            for start in range(0, len(ordered), 500):
                rows = session.execute(
                    select(Chunk, Document)
                    .join(Document, Document.id == Chunk.document_id)
                    .where(
                        Chunk.id.in_(ordered[start : start + 500]),
                        Document.status == DocumentStatus.READY,
                    )
                ).all()
                found.update({chunk.id: (chunk, document) for chunk, document in rows})
            session.expunge_all()
        return found

    def _ensure_knowledge_bases(self, knowledge_base_ids: Sequence[str]) -> None:
        with self._sessions() as session:
            found = set(
                session.scalars(
                    select(KnowledgeBase.id).where(KnowledgeBase.id.in_(knowledge_base_ids))
                )
            )
        missing = [kb_id for kb_id in knowledge_base_ids if kb_id not in found]
        if missing:
            raise NotFoundError("Knowledge base not found.", details={"ids": missing})
