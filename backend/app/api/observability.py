"""Observability endpoints: traces, dashboard aggregates and the active configuration."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import ObservabilityServiceDep
from app.schemas.observability import TraceList, TraceRead, TraceSummary

router = APIRouter(prefix="/observability", tags=["observability"])

TraceKind = Literal["answer", "conversation_turn", "search", "document"]


@router.get("/traces", response_model=TraceList)
def list_traces(
    service: ObservabilityServiceDep,
    kind: TraceKind | None = None,
    status: str | None = Query(default=None, max_length=16),
    knowledge_base_id: str | None = Query(default=None, max_length=32),
    min_total_ms: Annotated[float | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TraceList:
    rows, total = service.list_traces(
        kind=kind,
        status=status,
        knowledge_base_id=knowledge_base_id,
        min_total_ms=min_total_ms,
        limit=limit,
        offset=offset,
    )
    return TraceList(
        items=[TraceRead.model_validate(r, from_attributes=True) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/traces/{trace_id}", response_model=TraceRead)
def get_trace(trace_id: str, service: ObservabilityServiceDep) -> TraceRead:
    return TraceRead.model_validate(service.get_trace(trace_id), from_attributes=True)


@router.get("/summary", response_model=TraceSummary)
def summary(
    service: ObservabilityServiceDep,
    kind: TraceKind = "answer",
    hours: Annotated[float, Query(gt=0, le=24 * 90)] = 24,
    knowledge_base_id: str | None = Query(default=None, max_length=32),
) -> TraceSummary:
    data = service.summary(kind, window=timedelta(hours=hours), knowledge_base_id=knowledge_base_id)
    return TraceSummary.model_validate(data)


@router.get("/config")
async def configuration(service: ObservabilityServiceDep) -> dict[str, Any]:
    """Active model configuration and runtime facts (asks llama-server for its /props)."""
    return await run_in_threadpool(service.configuration)
