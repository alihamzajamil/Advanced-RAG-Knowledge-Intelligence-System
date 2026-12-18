"""Trace recording and aggregation."""

from __future__ import annotations

from datetime import timedelta

import pytest
import structlog
from sqlalchemy import func, select

from app.core.config import ObservabilitySettings, Settings
from app.core.errors import NotFoundError
from app.database.session import create_db_engine, create_session_factory
from app.database.types import utcnow
from app.models.trace import Trace
from app.services.observability import tracing
from app.services.observability.service import _bucket_minutes, summarise
from app.services.observability.tracing import NULL_TRACER, Tracer


@pytest.fixture
def tracer_and_sessions(settings: Settings) -> tuple[Tracer, object]:
    sessions = create_session_factory(create_db_engine(settings.database_url))
    return Tracer(sessions, ObservabilitySettings(max_traces=100)), sessions


def count(sessions: object) -> int:
    with sessions() as session:  # type: ignore[operator]
        return int(session.scalar(select(func.count()).select_from(Trace)))


def test_trace_is_recorded_once_with_the_request_id(tracer_and_sessions: tuple) -> None:
    tracer, sessions = tracer_and_sessions
    with structlog.contextvars.bound_contextvars(request_id="req-42"):
        trace = tracer.start("search", knowledge_base_id="kb")
    trace.stage("keyword_search", 1.234567)
    trace.stage("ignored", None)
    trace.set(mode="keyword", absent=None)
    trace.finish("ok")
    trace.finish("failed")  # ignored
    assert trace.recorded
    with sessions() as session:
        (row,) = session.scalars(select(Trace)).all()
    assert row.status == "ok" and row.request_id == "req-42"
    assert row.stages == {"keyword_search": 1.23} and row.attributes == {"mode": "keyword"}
    assert row.total_ms >= 0


def test_explicit_total_and_error_descriptions(tracer_and_sessions: tuple) -> None:
    tracer, sessions = tracer_and_sessions
    trace = tracer.start("answer")
    trace.stage("total", 99.0)
    trace.finish("failed", error=NotFoundError("Knowledge base x not found"))
    other = tracer.start("answer")
    other.finish("failed", error=ValueError("boom"))
    with sessions() as session:
        rows = {r.total_ms: r for r in session.scalars(select(Trace)).all()}
    assert rows[99.0].error == "not_found: Knowledge base x not found"
    assert "total" not in rows[99.0].stages
    assert [r.error for r in rows.values() if r.total_ms != 99.0] == ["ValueError: boom"]


def test_storage_failures_never_break_the_operation(tracer_and_sessions: tuple) -> None:
    _tracer, _ = tracer_and_sessions

    class Broken:
        def write(self, trace: Trace) -> None:
            raise RuntimeError("disk full")

    trace = tracing.TraceBuilder(Broken(), "answer")
    trace.finish("answered")  # logged, not raised
    assert trace.recorded


def test_disabled_and_null_tracers_store_nothing(settings: Settings) -> None:
    sessions = create_session_factory(create_db_engine(settings.database_url))
    Tracer(sessions, ObservabilitySettings(enabled=False)).start("answer").finish("answered")
    NULL_TRACER.start("answer").finish("answered")
    assert count(sessions) == 0
    assert Tracer(None, ObservabilitySettings(store_questions=False)).question("q") is None


def test_old_traces_are_pruned(tracer_and_sessions: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    tracer, sessions = tracer_and_sessions
    monkeypatch.setattr(tracing, "PRUNE_EVERY", 50)
    for _ in range(150):
        tracer.start("search").finish("ok")
    assert count(sessions) <= 150 - 49  # pruned to 100 at the 100th and 150th writes
    assert count(sessions) >= 100


def make(status: str, total: float, minutes_ago: float, **attributes: object) -> Trace:
    return Trace(
        kind="answer",
        status=status,
        total_ms=total,
        stages={"retrieval": total / 2},
        attributes=attributes,
        created_at=utcnow() - timedelta(minutes=minutes_ago),
    )


def test_summarise() -> None:
    until = utcnow()
    since = until - timedelta(hours=1)
    rows = [
        make("answered", 1000, 50, tokens={"prompt": 1000, "cached": 200, "completion": 50}),
        make("answered", 3000, 10, tokens={"prompt": 1000, "cached": 800, "completion": 70}),
        make("refused", 20, 10, retrieved_chunks=10),
        make("failed", 99999, 5),
    ]
    out = summarise(rows, since=since, until=until)
    assert out["count"] == 4 and out["error_rate"] == 0.25
    assert out["statuses"] == {"answered": 2, "refused": 1, "failed": 1}
    assert out["total_ms"]["count"] == 3 and out["total_ms"]["max"] == 3000  # failed excluded
    assert out["stages_ms"]["retrieval"]["p50"] == 500
    assert out["values"]["completion"]["mean"] == 60
    assert out["prompt_cache_hit_ratio"] == 0.5
    points = out["timeseries"]["points"]
    assert out["timeseries"]["bucket_minutes"] == 1
    assert sum(p["count"] for p in points) == 4 and sum(p["failed"] for p in points) == 1
    assert [s["total_ms"] for s in out["slowest"]] == [3000, 1000, 20]


@pytest.mark.parametrize(
    ("hours", "minutes"), [(0.5, 1), (1, 1), (4, 5), (24, 60), (24 * 7, 360), (24 * 90, 1440)]
)
def test_bucket_size(hours: float, minutes: int) -> None:
    assert _bucket_minutes(timedelta(hours=hours)) == minutes


def test_token_stats_skip_rates_for_cached_prompts() -> None:
    from app.services.generation.service import _token_stats
    from app.services.llm.client import Completion

    cold = Completion("stop", 600, 100, 40, prompt_ms=10_000.0, generation_ms=4_000.0)
    assert _token_stats(cold) == {
        "prompt": 600,
        "cached": 100,
        "completion": 40,
        "prompt_per_s": 50.0,
        "decode_per_s": 10.0,
    }
    warm = Completion("stop", 844, 843, 20, prompt_ms=134.0, generation_ms=2_000.0)
    assert _token_stats(warm)["prompt_per_s"] is None
    assert _token_stats(Completion("stop"))["decode_per_s"] is None
