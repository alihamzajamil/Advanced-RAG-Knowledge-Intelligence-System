"""Search endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import RetrievalServiceDep
from app.schemas.search import SearchHitRead, SearchRequest, SearchResponse

router = APIRouter(tags=["search"])


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


@router.post(
    "/knowledge-bases/{knowledge_base_id}/search",
    response_model=SearchResponse,
    summary="Find the chunks most relevant to a query",
    description=(
        "Hybrid retrieval by default: dense (embedding) and keyword (BM25) candidates fused "
        "with Reciprocal Rank Fusion, then reordered by a cross-encoder. Every hit carries its "
        "component scores and citation data (document, pages, sections, offsets)."
    ),
)
def search_knowledge_base(
    knowledge_base_id: str, body: SearchRequest, service: RetrievalServiceDep
) -> SearchResponse:
    result = service.search(
        knowledge_base_id,
        body.query,
        top_k=body.top_k,
        mode=body.mode,
        rerank=body.rerank,
        document_ids=body.document_ids,
    )
    return SearchResponse(
        query=body.query,
        mode=result.mode,
        reranked=result.reranked,
        embedding_model=result.embedding_model,
        reranker_model=result.reranker_model,
        candidates=result.candidates,
        timings_ms=result.timings_ms,
        hits=[
            SearchHitRead(
                rank=hit.rank,
                score=round(hit.score, 6),
                dense_score=_round(hit.dense_score),
                dense_rank=hit.dense_rank,
                keyword_score=_round(hit.keyword_score),
                keyword_rank=hit.keyword_rank,
                fusion_score=_round(hit.fusion_score),
                rerank_score=_round(hit.rerank_score),
                pre_rerank_rank=hit.pre_rerank_rank,
                chunk_id=hit.chunk.id,
                document_id=hit.document.id,
                filename=hit.document.filename,
                title=hit.document.title,
                text=hit.chunk.text,
                char_start=hit.chunk.char_start,
                char_end=hit.chunk.char_end,
                page_start=hit.chunk.page_start,
                page_end=hit.chunk.page_end,
                section_path=hit.chunk.section_path,
                section_paths=hit.chunk.section_paths,
            )
            for hit in result.hits
        ],
    )
