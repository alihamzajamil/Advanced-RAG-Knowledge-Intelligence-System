"""Observability API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class TraceRead(BaseModel):
    id: str
    kind: str
    status: str
    request_id: str | None
    knowledge_base_id: str | None
    subject_id: str | None
    total_ms: float
    stages: dict[str, float]
    attributes: dict[str, Any]
    error: str | None
    created_at: datetime


class TraceList(BaseModel):
    items: list[TraceRead]
    total: int
    limit: int
    offset: int


class Distribution(BaseModel):
    count: int
    mean: float | None
    p50: float | None
    p95: float | None
    max: float | None


class TimeseriesPoint(BaseModel):
    start: datetime
    count: int
    failed: int
    p50_ms: float | None
    p95_ms: float | None


class Timeseries(BaseModel):
    bucket_minutes: int
    points: list[TimeseriesPoint]


class SlowTrace(BaseModel):
    id: str
    created_at: datetime
    total_ms: float
    status: str


class TraceSummary(BaseModel):
    """Aggregates over one kind of trace in a time window. Latency figures cover completed
    operations; failed and cancelled ones count towards ``error_rate``."""

    kind: str
    since: datetime
    until: datetime
    count: int
    statuses: dict[str, int]
    error_rate: float | None
    total_ms: Distribution
    stages_ms: dict[str, Distribution]
    values: dict[str, Distribution]
    prompt_cache_hit_ratio: float | None
    timeseries: Timeseries
    slowest: list[SlowTrace]
