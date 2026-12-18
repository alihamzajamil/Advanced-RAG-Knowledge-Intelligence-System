"""Reading traces back: lists, aggregates for the performance dashboard, configuration."""

from __future__ import annotations

import os
import platform
import resource
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import __version__
from app.core.config import Settings
from app.core.errors import NotFoundError
from app.database.types import utcnow
from app.models.trace import Trace
from app.services.llm.client import LLMClient
from app.utils.stats import describe, percentile

TRACE_KINDS = ("answer", "conversation_turn", "search", "document")
FAILED = ("failed", "cancelled")


def _peak_rss_mb() -> float:
    """Peak resident memory of this process (ru_maxrss: bytes on macOS, KiB on Linux)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    scale = 1 if sys.platform == "darwin" else 1024
    return round(peak * scale / 1024 / 1024, 1)


def _bucket_minutes(window: timedelta) -> int:
    minutes = window.total_seconds() / 60
    for size in (1, 5, 15, 60, 360, 1440):
        if minutes / size <= 60:
            return size
    return 1440


class ObservabilityService:
    def __init__(
        self, session_factory: sessionmaker[Session], settings: Settings, llm: LLMClient
    ) -> None:
        self._sessions = session_factory
        self._settings = settings
        self._llm = llm
        self._started = time.monotonic()

    # --- traces -------------------------------------------------------------------------------

    def list_traces(
        self,
        *,
        kind: str | None = None,
        status: str | None = None,
        knowledge_base_id: str | None = None,
        min_total_ms: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Trace], int]:
        query = select(Trace)
        if kind:
            query = query.where(Trace.kind == kind)
        if status:
            query = query.where(Trace.status == status)
        if knowledge_base_id:
            query = query.where(Trace.knowledge_base_id == knowledge_base_id)
        if min_total_ms is not None:
            query = query.where(Trace.total_ms >= min_total_ms)
        with self._sessions() as session:
            total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
            rows = session.scalars(
                query.order_by(Trace.created_at.desc(), Trace.id).limit(limit).offset(offset)
            ).all()
            return list(rows), total

    def get_trace(self, trace_id: str) -> Trace:
        with self._sessions() as session:
            trace = session.get(Trace, trace_id)
            if trace is None:
                raise NotFoundError(f"Trace {trace_id} not found")
            return trace

    # --- dashboard ------------------------------------------------------------------------------

    def summary(
        self, kind: str, *, window: timedelta, knowledge_base_id: str | None = None
    ) -> dict[str, Any]:
        until = utcnow()
        since = until - window
        query = select(Trace).where(Trace.kind == kind, Trace.created_at >= since)
        if knowledge_base_id:
            query = query.where(Trace.knowledge_base_id == knowledge_base_id)
        with self._sessions() as session:
            traces = list(session.scalars(query.order_by(Trace.created_at)).all())
        return {
            "kind": kind,
            "since": since,
            "until": until,
            **summarise(traces, since=since, until=until),
        }

    # --- configuration ------------------------------------------------------------------------

    def configuration(self) -> dict[str, Any]:
        s = self._settings
        server_info = getattr(self._llm, "server_info", None)
        llm: dict[str, Any] = {"base_url": str(s.llm.base_url)}
        llm |= server_info() if callable(server_info) else {"reachable": None}
        return {
            "app": {"version": __version__, "environment": s.environment},
            "models": {
                "llm": llm,
                "embedding": {
                    "model": s.embedding.model_name,
                    "contextual_headers": s.embedding.contextual_headers,
                    "cache_enabled": s.embedding.cache_enabled,
                    "batch_size": s.embedding.batch_size,
                },
                "reranker": {
                    "model": s.retrieval.reranker_model,
                    "candidates": s.retrieval.rerank_candidates,
                },
            },
            "retrieval": s.retrieval.model_dump(mode="json"),
            "generation": s.generation.model_dump(mode="json"),
            "chunking": s.chunking.model_dump(mode="json"),
            "conversations": s.conversations.model_dump(mode="json"),
            "vector_store": "server" if s.vector_store.url else "embedded",
            "runtime": {
                "python": platform.python_version(),
                "system": f"{platform.system()} {platform.release()}",
                "machine": platform.machine(),
                "cpu_count": os.cpu_count(),
                "peak_rss_mb": _peak_rss_mb(),
                "uptime_s": round(time.monotonic() - self._started, 1),
            },
        }


def summarise(traces: Sequence[Trace], *, since: datetime, until: datetime) -> dict[str, Any]:
    """Aggregates over traces of one kind: counts, per-stage latency, tokens, throughput and a
    time series. Failed and cancelled traces count towards the error rate but not latency."""
    completed = [t for t in traces if t.status not in FAILED]
    stage_values: dict[str, list[float]] = defaultdict(list)
    for trace in completed:
        for name, ms in trace.stages.items():
            stage_values[name].append(ms)
    tokens: dict[str, list[float]] = defaultdict(list)
    for trace in completed:
        for key, value in (trace.attributes.get("tokens") or {}).items():
            if isinstance(value, int | float):
                tokens[key].append(float(value))
        for key in ("retrieved_chunks", "sources", "context_tokens", "chunks", "pages"):
            value = trace.attributes.get(key)
            if isinstance(value, int | float):
                tokens[key].append(float(value))
    prompts = [
        (t.attributes["tokens"].get("cached") or 0, t.attributes["tokens"]["prompt"])
        for t in completed
        if (t.attributes.get("tokens") or {}).get("prompt")
    ]
    statuses = Counter(t.status for t in traces)
    failed = sum(statuses[s] for s in FAILED)
    slowest = sorted(completed, key=lambda t: -t.total_ms)[:5]
    return {
        "count": len(traces),
        "statuses": dict(statuses),
        "error_rate": round(failed / len(traces), 4) if traces else None,
        "total_ms": describe([t.total_ms for t in completed]),
        "stages_ms": {name: describe(values) for name, values in stage_values.items()},
        "values": {name: describe(values) for name, values in tokens.items()},
        "prompt_cache_hit_ratio": round(sum(c for c, _ in prompts) / sum(p for _, p in prompts), 4)
        if prompts
        else None,
        "timeseries": _timeseries(traces, since=since, until=until),
        "slowest": [
            {"id": t.id, "created_at": t.created_at, "total_ms": t.total_ms, "status": t.status}
            for t in slowest
        ],
    }


def _timeseries(traces: Sequence[Trace], *, since: datetime, until: datetime) -> dict[str, Any]:
    size = _bucket_minutes(until - since)
    width = timedelta(minutes=size)
    count = max(1, int((until - since) / width) + 1)
    buckets: list[list[Trace]] = [[] for _ in range(count)]
    for trace in traces:
        index = int((trace.created_at - since) / width)
        if 0 <= index < count:
            buckets[index].append(trace)
    points = []
    for i, items in enumerate(buckets):
        latencies = [t.total_ms for t in items if t.status not in FAILED]
        points.append(
            {
                "start": since + i * width,
                "count": len(items),
                "failed": sum(t.status in FAILED for t in items),
                "p50_ms": percentile(latencies, 0.5),
                "p95_ms": percentile(latencies, 0.95),
            }
        )
    return {"bucket_minutes": size, "points": points}
