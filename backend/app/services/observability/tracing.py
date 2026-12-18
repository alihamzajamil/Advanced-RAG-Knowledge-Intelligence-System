"""Request tracing: stage timings, counters and model configuration per operation.

A :class:`TraceBuilder` is started when an operation begins (an answer, a conversation turn, a
search, a document), collects stages and attributes as the pipeline runs, and is recorded
exactly once when it finishes, fails or is cancelled. Recording never breaks the operation: a
failure to store a trace is logged and ignored.

Stage names are dotted: ``retrieval.rerank`` is part of ``retrieval``. Durations are in
milliseconds of wall-clock time.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from typing import Any, Protocol

import structlog
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import ObservabilitySettings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.models.trace import Trace

logger = get_logger(__name__)

PRUNE_EVERY = 100
QUESTION_CHARS = 300


class TraceSink(Protocol):
    def write(self, trace: Trace) -> None: ...


class TraceBuilder:
    def __init__(
        self,
        sink: TraceSink | None,
        kind: str,
        *,
        knowledge_base_id: str | None = None,
        subject_id: str | None = None,
    ) -> None:
        self._sink = sink
        self.kind = kind
        self.knowledge_base_id = knowledge_base_id
        self.subject_id = subject_id
        self.stages: dict[str, float] = {}
        self.attributes: dict[str, Any] = {}
        self._started = time.perf_counter()
        # Requests run in worker threads with the request's context copied in.
        self._request_id = structlog.contextvars.get_contextvars().get("request_id")
        self._recorded = False

    @property
    def recorded(self) -> bool:
        return self._recorded

    def stage(self, name: str, ms: float | None) -> None:
        if ms is not None:
            self.stages[name] = round(float(ms), 2)

    def stages_from(self, timings: Mapping[str, float], prefix: str = "") -> None:
        for name, ms in timings.items():
            self.stage(f"{prefix}{name}", ms)

    def set(self, **attributes: Any) -> None:
        self.attributes.update({k: v for k, v in attributes.items() if v is not None})

    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self._started) * 1000, 2)

    def finish(self, status: str, *, error: BaseException | str | None = None) -> None:
        """Record the trace (once; later calls are ignored)."""
        if self._recorded:
            return
        self._recorded = True
        if self._sink is None:
            return
        total = self.stages.get("total", self.elapsed_ms())
        stages = {k: v for k, v in self.stages.items() if k != "total"}
        trace = Trace(
            kind=self.kind,
            status=status,
            request_id=self._request_id,
            knowledge_base_id=self.knowledge_base_id,
            subject_id=self.subject_id,
            total_ms=total,
            stages=stages,
            attributes=self.attributes,
            error=_describe(error),
        )
        try:
            self._sink.write(trace)
        except Exception:
            logger.warning("trace.write_failed", kind=self.kind, exc_info=True)


def _describe(error: BaseException | str | None) -> str | None:
    if error is None:
        return None
    if isinstance(error, str):
        return error[:500]
    if isinstance(error, AppError):
        return f"{error.code}: {error.message}"[:500]
    return f"{type(error).__name__}: {error}"[:500]


class Tracer:
    """Starts traces; stores them in the database when enabled."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None,
        settings: ObservabilitySettings | None = None,
    ) -> None:
        self._settings = settings or ObservabilitySettings()
        self._sink = (
            _DatabaseSink(session_factory, self._settings.max_traces)
            if session_factory is not None and self._settings.enabled
            else None
        )

    @property
    def store_questions(self) -> bool:
        return self._settings.store_questions

    def start(
        self,
        kind: str,
        *,
        knowledge_base_id: str | None = None,
        subject_id: str | None = None,
    ) -> TraceBuilder:
        return TraceBuilder(
            self._sink, kind, knowledge_base_id=knowledge_base_id, subject_id=subject_id
        )

    def question(self, text: str) -> str | None:
        return text[:QUESTION_CHARS] if self._settings.store_questions else None


NULL_TRACER = Tracer(None)


class _DatabaseSink:
    def __init__(self, session_factory: sessionmaker[Session], max_traces: int) -> None:
        self._sessions = session_factory
        self._max = max_traces
        self._lock = threading.Lock()
        self._written = 0

    def write(self, trace: Trace) -> None:
        with self._sessions.begin() as session:
            session.add(trace)
        with self._lock:
            self._written += 1
            prune = self._written % PRUNE_EVERY == 0
        if prune:
            self.prune()

    def prune(self) -> int:
        with self._sessions.begin() as session:
            cutoff = session.scalar(
                select(Trace.created_at)
                .order_by(Trace.created_at.desc())
                .offset(self._max)
                .limit(1)
            )
            if cutoff is None:
                return 0
            result = session.execute(delete(Trace).where(Trace.created_at <= cutoff))
            removed = int(getattr(result, "rowcount", 0) or 0)
        logger.info("trace.pruned", removed=removed)
        return removed
