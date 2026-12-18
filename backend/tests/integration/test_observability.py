"""Traces recorded by the pipeline, and the observability API that reads them."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import ObservabilitySettings, Settings
from app.services.observability.tracing import Tracer
from tests.fakes import create_test_app
from tests.integration.test_answers_api import ask, llm, setup_kb
from tests.integration.test_conversations_api import new_conversation, say

pytestmark = pytest.mark.integration

API = "/api/v1/observability"


def traces(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    response = client.get(f"{API}/traces", params=params)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def test_document_processing_is_traced(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    (trace,) = traces(client, kind="document")
    assert trace["status"] == "ok" and trace["knowledge_base_id"] == kb_id
    assert list(trace["stages"]) == ["extract", "chunk", "embed", "index"]
    attributes = trace["attributes"]
    assert attributes["format"] == "markdown" and attributes["chunks"] >= 3
    assert attributes["embedding_cache_misses"] == attributes["chunks"]
    assert attributes["chunking"]["chunk_size"] == 32
    assert attributes["models"] == {"embedding": "BAAI/bge-small-en-v1.5"}


def test_answer_trace_has_stages_tokens_and_configuration(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    response = client.post(
        f"/api/v1/knowledge-bases/{kb_id}/ask",
        json={"question": "How many vacation days do employees receive?", "verify": True},
        headers={"X-Request-ID": "trace-test-1"},
    )
    assert response.status_code == 200
    (trace,) = traces(client, kind="answer")
    assert trace["status"] == "answered" and trace["request_id"] == "trace-test-1"
    stages = trace["stages"]
    assert list(stages)[:3] == ["retrieval", "retrieval.embed_query", "retrieval.dense_search"]
    for name in (
        "retrieval.keyword_search",
        "retrieval.rerank",
        "context",
        "time_to_first_token",
        "generation",
        "generation.prompt",
        "generation.decode",
        "verification",
    ):
        assert name in stages, name
    assert trace["total_ms"] >= stages["retrieval"]
    a = trace["attributes"]
    assert a["question"] == "How many vacation days do employees receive?"
    assert a["mode"] == "hybrid" and a["reranked"] is True
    assert a["retrieved_chunks"] >= a["sources"] >= 1
    assert a["candidates"]["fused"] >= 1
    assert a["tokens"]["prompt"] > 0 and a["tokens"]["completion"] > 0
    assert a["tokens"]["decode_per_s"] > 0
    assert a["models"] == {
        "llm": "test-llm.gguf",
        "embedding": "BAAI/bge-small-en-v1.5",
        "reranker": "test-overlap",
    }
    assert a["config"]["verify"] is True and a["config"]["context_tokens"] == 1000
    assert a["verification"] == "supported" and a["grounding"] == "grounded"

    detail = client.get(f"{API}/traces/{trace['id']}").json()
    assert detail == trace


def test_refusals_and_failures_are_traced(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    ask(client, kb_id, question="zebra quokka xylophone")
    llm(app).fail_tokenize = True
    response = client.post(
        f"/api/v1/knowledge-bases/{kb_id}/ask", json={"question": "vacation days?"}
    )
    assert response.status_code == 503
    refused, failed = sorted(traces(client, kind="answer"), key=lambda t: t["status"], reverse=True)
    assert refused["status"] == "refused"
    assert refused["attributes"]["refusal_reason"] == "insufficient_evidence"
    assert "generation" not in refused["stages"]
    assert failed["status"] == "failed" and failed["error"].startswith("llm_unavailable")
    assert failed["attributes"]["question"] == "vacation days?"


def test_streaming_disconnect_is_traced_as_cancelled(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    service = app.state.answer_service
    prepared = service.prepare(kb_id, "How many vacation days do employees receive?")
    events = service.generate(prepared)
    next(events)  # sources
    next(events)  # first token
    events.close()
    (trace,) = traces(client, kind="answer")
    assert trace["status"] == "cancelled"


def test_conversation_turns_include_the_rewrite(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    say(client, conversation["id"], "How many vacation days do employees receive?")
    say(client, conversation["id"], "And how do they carry over?")
    first, second = reversed(traces(client, kind="conversation_turn"))
    assert first["subject_id"] == conversation["id"]
    assert first["attributes"]["rewrite"]["rewritten"] is False
    assert second["attributes"]["rewrite"]["rewritten"] is True
    assert second["attributes"]["rewrite"]["standalone"].startswith("And how do they carry over")
    assert next(iter(second["stages"])) == "rewrite"
    assert second["attributes"]["history_turns"] == 1
    # A conversation turn is one trace, not an extra "answer" trace.
    assert traces(client, kind="answer") == []


def test_search_is_traced(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    response = client.post(
        f"/api/v1/knowledge-bases/{kb_id}/search",
        json={"query": "hotel limit", "mode": "keyword", "rerank": False},
    )
    assert response.status_code == 200
    (trace,) = traces(client, kind="search")
    assert trace["stages"] == {
        "keyword_search": trace["stages"]["keyword_search"],
        "resolve": trace["stages"]["resolve"],
    }
    assert trace["attributes"]["mode"] == "keyword" and trace["attributes"]["reranked"] is False
    missing = client.post(f"/api/v1/knowledge-bases/{'0' * 32}/search", json={"query": "x"})
    assert missing.status_code == 404
    assert [t["status"] for t in traces(client, kind="search")] == ["failed", "ok"]


def test_summary_aggregates_traces(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    for _ in range(3):
        ask(client, kb_id, question="How many vacation days do employees receive?")
    ask(client, kb_id, question="zebra quokka xylophone")
    summary = client.get(f"{API}/summary", params={"kind": "answer", "hours": 1}).json()
    assert summary["count"] == 4
    assert summary["statuses"] == {"answered": 3, "refused": 1}
    assert summary["error_rate"] == 0.0
    assert summary["total_ms"]["count"] == 4
    assert summary["stages_ms"]["generation"]["count"] == 3
    assert summary["stages_ms"]["retrieval"]["count"] == 4
    assert summary["values"]["prompt"]["count"] == 3
    assert summary["prompt_cache_hit_ratio"] == 0.0  # the fake LLM reports no cache hits
    series = summary["timeseries"]
    assert series["bucket_minutes"] == 1
    assert sum(p["count"] for p in series["points"]) == 4
    assert len(summary["slowest"]) == 4

    empty = client.get(f"{API}/summary", params={"kind": "search"}).json()
    assert empty["count"] == 0 and empty["error_rate"] is None
    assert empty["timeseries"]["bucket_minutes"] == 60


def test_trace_filters_and_validation(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    ask(client, kb_id, question="How many vacation days do employees receive?")
    assert len(traces(client)) == 2  # document + answer
    assert len(traces(client, knowledge_base_id=kb_id, status="answered")) == 1
    assert traces(client, min_total_ms=10**9) == []
    page = client.get(f"{API}/traces", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 2 and len(page["items"]) == 1
    assert client.get(f"{API}/traces", params={"kind": "nope"}).status_code == 422
    assert client.get(f"{API}/traces/{'0' * 32}").status_code == 404
    assert client.get(f"{API}/summary", params={"hours": 0}).status_code == 422


def test_configuration(client: TestClient) -> None:
    config = client.get(f"{API}/config").json()
    assert config["models"]["embedding"]["model"] == "BAAI/bge-small-en-v1.5"
    assert config["models"]["reranker"]["model"] == "cross-encoder/ms-marco-MiniLM-L6-v2"
    # The fake LLM has no /props; the real client reports model, context size and slots.
    assert config["models"]["llm"]["reachable"] is None
    assert config["generation"]["min_rerank_score"] == 0.003
    assert config["runtime"]["peak_rss_mb"] > 0 and config["vector_store"] == "embedded"


def test_tracing_can_be_disabled(settings: Settings) -> None:
    disabled = settings.model_copy(update={"observability": ObservabilitySettings(enabled=False)})
    app = create_test_app(disabled)
    with TestClient(app) as client:
        kb_id = setup_kb(client, app)
        ask(client, kb_id, question="How many vacation days do employees receive?")
        assert traces(client) == []
    assert isinstance(app.state.tracer, Tracer)
