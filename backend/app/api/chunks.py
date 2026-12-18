"""Chunk listing, and chunking previews and comparisons that store nothing."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.dependencies import ChunkingServiceDep
from app.schemas.chunks import (
    ChunkingStatsRead,
    ChunkList,
    ChunkRead,
    CompareItem,
    CompareRequest,
    CompareResponse,
    PreviewChunk,
    PreviewRequest,
    PreviewResponse,
)

router = APIRouter(tags=["chunks"])


@router.get("/documents/{document_id}/chunks", response_model=ChunkList)
def list_chunks(
    document_id: str,
    service: ChunkingServiceDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ChunkList:
    chunks, total = service.list_chunks(document_id, offset=offset, limit=limit)
    return ChunkList(
        items=[ChunkRead.model_validate(chunk) for chunk in chunks],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/documents/{document_id}/chunking/preview",
    response_model=PreviewResponse,
    summary="Chunk a processed document with given settings, without storing anything",
)
def preview_chunking(
    document_id: str, body: PreviewRequest, service: ChunkingServiceDep
) -> PreviewResponse:
    (preview,) = service.preview(document_id, [body.config])
    return PreviewResponse(
        config=body.config,
        tokenizer=preview.result.tokenizer,
        total_tokens=preview.result.total_tokens,
        stats=ChunkingStatsRead.from_stats(preview.stats),
        chunks=[PreviewChunk.from_chunk(c) for c in preview.result.chunks[: body.max_chunks]],
    )


@router.post(
    "/documents/{document_id}/chunking/compare",
    response_model=CompareResponse,
    summary="Compare up to 6 chunking settings on a processed document",
    description=(
        "Structural statistics only (sizes, coverage, overlap cost, boundary alignment). "
        "Retrieval quality is measured by the evaluation framework, not here."
    ),
)
def compare_chunking(
    document_id: str, body: CompareRequest, service: ChunkingServiceDep
) -> CompareResponse:
    previews = service.preview(document_id, body.configs)
    return CompareResponse(
        document_id=document_id,
        total_tokens=previews[0].result.total_tokens,
        results=[
            CompareItem(
                config=item.result.config,
                tokenizer=item.result.tokenizer,
                stats=ChunkingStatsRead.from_stats(item.stats),
            )
            for item in previews
        ],
    )
