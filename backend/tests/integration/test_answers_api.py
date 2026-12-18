"""Question answering through the HTTP API, with model-free fakes for every model."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fakes import ExtractiveLLM

pytestmark = pytest.mark.integration

API = "/api/v1"

HANDBOOK = (
    b"# Handbook\n\n## Leave\n\nEmployees receive twenty five vacation days per year. Unused "
    b"days carry over once.\n\n## Travel\n\nBook flights through the travel portal. Hotels are "
    b"reimbursed up to 180 dollars per night.\n\n## Security\n\nPasswords rotate every ninety "
    b"days. Laptops use disk encryption.\n"
)
CHUNKING = {"chunk_size": 32, "chunk_overlap": 0, "min_chunk_size": 4, "max_chunk_size": 64}


def setup_kb(client: TestClient, app: FastAPI, *files: tuple[str, bytes]) -> str:
    kb = client.post(f"{API}/knowledge-bases", json={"name": "HR", "chunking": CHUNKING}).json()
    response = client.post(
        f"{API}/knowledge-bases/{kb['id']}/documents",
        files=[("files", (name, data, "text/markdown")) for name, data in files]
        or [("files", ("handbook.md", HANDBOOK, "text/markdown"))],
    )
    assert response.status_code == 202
    assert app.state.ingestion_worker.wait_until_idle(15)
    kb_id: str = kb["id"]
    return kb_id


def llm(app: FastAPI) -> ExtractiveLLM:
    fake: ExtractiveLLM = app.state.answer_service._llm
    return fake


def ask(client: TestClient, kb_id: str, **body: Any) -> dict[str, Any]:
    response = client.post(f"{API}/knowledge-bases/{kb_id}/ask", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def events(client: TestClient, kb_id: str, **body: Any) -> list[tuple[str, Any]]:
    with client.stream(
        "POST", f"{API}/knowledge-bases/{kb_id}/ask", json={**body, "stream": True}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        raw = response.read().decode()
    parsed = []
    for block in raw.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        parsed.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return parsed


def test_answer_cites_its_sources(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = ask(client, kb_id, question="How many vacation days do employees receive?")
    assert body["status"] == "answered" and body["refusal_reason"] is None
    assert body["answer"] == "Employees receive twenty five vacation days per year [Source 1]."
    assert body["citations"] == [1]
    first = body["sources"][0]
    assert first["number"] == 1 and first["cited"] is True
    assert first["section_path"] == ["Handbook", "Leave"] and first["filename"] == "handbook.md"
    assert "twenty five vacation days" in first["text"]
    assert all(not s["cited"] for s in body["sources"][1:])
    assert body["grounding"]["status"] == "grounded"
    assert body["llm"]["model"] == "test-llm.gguf" and body["llm"]["finish_reason"] == "stop"
    retrieval = body["retrieval"]
    assert retrieval["reranked"] and retrieval["top_rerank_score"] > 0
    assert retrieval["context_tokens"] == sum(s["tokens"] for s in body["sources"])
    assert set(body["timings_ms"]) >= {"retrieval", "context", "generation", "total"}
    assert body["warnings"] == []
    # The model saw the fixed system prompt and the numbered sources.
    system, user = llm(app).calls[-1]
    assert system.role == "system" and user.content.startswith(
        "Sources:\n\n<source>\n[Source 1] handbook.md"
    )


def test_weak_evidence_is_refused_without_calling_the_llm(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = ask(client, kb_id, question="Quantum chromodynamics lattice gauge theory")
    assert body["status"] == "refused" and body["refusal_reason"] == "insufficient_evidence"
    assert body["retrieval"]["top_rerank_score"] == 0.0  # overlap reranker: no shared words
    assert body["sources"] == [] and body["llm"] is None and body["grounding"] is None
    assert llm(app).calls == []


def test_no_results_is_refused(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = ask(client, kb_id, question="the of and", mode="keyword")
    assert body["refusal_reason"] == "no_results" and llm(app).calls == []


def test_model_declining_is_reported_as_a_refusal(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).reply = "NOT_FOUND"
    body = ask(client, kb_id, question="Who approves vacation days?")
    assert body["status"] == "refused" and body["refusal_reason"] == "model_declined"
    assert body["answer"] == (
        "I could not find sufficient information in your uploaded documents to answer this "
        "question."
    )
    assert body["sources"] and body["llm"] is not None  # what the model saw stays visible


def test_without_reranking_the_evidence_gate_is_disabled(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = ask(client, kb_id, question="Quantum vacation theory", rerank=False)
    assert body["status"] == "answered"
    assert body["warnings"] == ["evidence_gate_disabled_without_reranking"]


def test_truncated_answers_and_bad_citations_are_reported(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).reply = "Employees receive 30 vacation days per year [Source 1][Source 7]."
    llm(app).finish_reason = "length"
    body = ask(client, kb_id, question="How many vacation days do employees receive?")
    assert body["warnings"] == ["answer_truncated"]
    assert body["citations"] == [1]
    grounding = body["grounding"]
    assert grounding["status"] == "partially_grounded"
    assert grounding["invalid_citations"] == [7] and grounding["unsupported_numbers"] == ["30"]


def test_duplicate_documents_are_used_once(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app, ("handbook.md", HANDBOOK), ("copy.md", HANDBOOK + b"\n"))
    body = ask(client, kb_id, question="How many vacation days do employees receive?")
    texts = [s["text"] for s in body["sources"]]
    assert len(texts) == len(set(texts))
    assert body["retrieval"]["skipped_duplicates"] >= 1


def test_streaming_sends_sources_tokens_then_the_full_answer(
    client: TestClient, app: FastAPI
) -> None:
    kb_id = setup_kb(client, app)
    stream = events(client, kb_id, question="How are hotels reimbursed?")
    names = [name for name, _ in stream]
    assert names[0] == "sources" and names[-1] == "done"
    assert set(names[1:-1]) == {"token"}
    sources_event, done = stream[0][1], stream[-1][1]
    assert sources_event["sources"][0]["section_path"][-1] == "Travel"
    assert sources_event["retrieval"]["reranked"] is True
    streamed = "".join(data["text"] for name, data in stream if name == "token")
    assert streamed == done["answer"] and done["status"] == "answered"
    assert done["citations"] == [1] and done["sources"][0]["cited"] is True


def test_streaming_never_shows_the_not_found_sentinel(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).reply = "NOT_FOUND"
    stream = events(client, kb_id, question="Who approves vacation days?")
    assert [name for name, _ in stream] == ["sources", "done"]
    assert stream[-1][1]["refusal_reason"] == "model_declined"


def test_streamed_refusal_has_no_tokens(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    stream = events(client, kb_id, question="Quantum chromodynamics")
    assert [name for name, _ in stream] == ["sources", "done"]
    assert stream[0][1]["sources"] == []


def test_llm_down_before_streaming_is_a_503(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).fail_tokenize = True
    for stream in (False, True):
        response = client.post(
            f"{API}/knowledge-bases/{kb_id}/ask",
            json={"question": "How many vacation days?", "stream": stream},
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "llm_unavailable"
    # Refusals need no LLM, so they still work.
    assert ask(client, kb_id, question="Quantum chromodynamics")["status"] == "refused"


def test_llm_failure_mid_stream_becomes_an_error_event(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).fail_stream = True
    stream = events(client, kb_id, question="How many vacation days?")
    assert [name for name, _ in stream] == ["sources", "token", "error"]
    error = stream[-1][1]["error"]
    assert error["code"] == "llm_unavailable" and error["request_id"]


def test_unexpected_failure_mid_stream_is_reported_without_details(
    client: TestClient, app: FastAPI
) -> None:
    kb_id = setup_kb(client, app)

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("secret internals")

    llm(app).stream_chat = broken  # type: ignore[method-assign]
    stream = events(client, kb_id, question="How many vacation days?")
    assert stream[-1] == (
        "error",
        {
            "error": {
                "code": "internal_error",
                "message": "Answer generation failed",
                "request_id": stream[-1][1]["error"]["request_id"],
            }
        },
    )


def test_ask_validates_input_and_knowledge_base(client: TestClient, app: FastAPI) -> None:
    assert (
        client.post(f"{API}/knowledge-bases/missing/ask", json={"question": "x"}).status_code == 404
    )
    kb_id = setup_kb(client, app)
    for bad in ({"question": "   "}, {"question": "x", "top_k": 0}, {"question": "x", "mode": "?"}):
        assert client.post(f"{API}/knowledge-bases/{kb_id}/ask", json=bad).status_code == 422


def test_verification_continues_the_same_conversation(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    question = "How many vacation days do employees receive?"
    plain = ask(client, kb_id, question=question)
    assert plain["verification"] is None and len(llm(app).calls) == 1

    body = ask(client, kb_id, question=question, verify=True)
    verification = body["verification"]
    assert verification["verdict"] == "supported" and verification["unsupported_claims"] == []
    assert "verification" in body["timings_ms"]
    answer_call, verify_call = llm(app).calls[-2:]
    # Same messages plus the answer and the check: the server's prompt cache covers the prefix.
    assert verify_call[:2] == answer_call
    assert verify_call[2].role == "assistant" and verify_call[2].content == body["answer"]
    assert verify_call[3].role == "user"


def test_verification_reports_unsupported_claims(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).verify_reply = "UNSUPPORTED\n- Days carry over twice.\n* Managers decide."
    body = ask(client, kb_id, question="How many vacation days?", verify=True)
    assert body["verification"]["verdict"] == "unsupported"
    assert body["verification"]["unsupported_claims"] == [
        "Days carry over twice.",
        "Managers decide.",
    ]
    llm(app).verify_reply = "I think it is fine."
    assert (
        ask(client, kb_id, question="How many vacation days?", verify=True)["verification"][
            "verdict"
        ]
        == "unclear"
    )


def test_verification_failure_keeps_the_answer(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).fail_verify = True
    body = ask(client, kb_id, question="How many vacation days?", verify=True)
    assert body["status"] == "answered" and body["verification"] is None
    assert body["warnings"] == ["verification_failed"]


def test_refusals_are_not_verified(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    llm(app).reply = "NOT_FOUND"
    body = ask(client, kb_id, question="Who approves vacation days?", verify=True)
    assert body["verification"] is None and len(llm(app).calls) == 1


def test_generation_settings_can_be_set_per_request(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    seen: list[tuple[int, float]] = []
    fake = llm(app)
    original = fake.stream_chat

    def spy(messages, *, max_tokens, temperature):  # type: ignore[no-untyped-def]
        seen.append((max_tokens, temperature))
        return original(messages, max_tokens=max_tokens, temperature=temperature)

    fake.stream_chat = spy  # type: ignore[method-assign]
    body = ask(
        client,
        kb_id,
        question="vacation days travel hotels passwords",
        temperature=0.7,
        max_answer_tokens=64,
        max_sources=1,
    )
    assert seen == [(64, 0.7)] and len(body["sources"]) == 1
    tight = ask(client, kb_id, question="vacation days travel hotels passwords", context_tokens=100)
    assert tight["retrieval"]["context_tokens"] <= 100 or len(tight["sources"]) == 1
    # Server defaults are untouched by per-request overrides.
    assert app.state.answer_service.settings.max_sources == 6
    bad = client.post(
        f"{API}/knowledge-bases/{kb_id}/ask", json={"question": "x", "temperature": 3}
    )
    assert bad.status_code == 422
