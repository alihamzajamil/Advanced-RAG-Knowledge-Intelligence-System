"""Conversations through the HTTP API: CRUD, follow-up rewriting, persistence, streaming."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.database.types import utcnow
from app.models.conversation import Message
from tests.fakes import ExtractiveLLM
from tests.integration.test_answers_api import setup_kb

pytestmark = pytest.mark.integration

API = "/api/v1"
NO_ANSWER = (
    "I could not find sufficient information in your uploaded documents to answer this question."
)


def llm(app: FastAPI) -> ExtractiveLLM:
    fake: ExtractiveLLM = app.state.answer_service._llm
    return fake


def new_conversation(client: TestClient, kb_id: str, **body: Any) -> dict[str, Any]:
    response = client.post(f"{API}/knowledge-bases/{kb_id}/conversations", json=body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def say(client: TestClient, conversation_id: str, question: str, **body: Any) -> dict[str, Any]:
    response = client.post(
        f"{API}/conversations/{conversation_id}/messages", json={"question": question, **body}
    )
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def stream(client: TestClient, conversation_id: str, question: str) -> list[tuple[str, Any]]:
    with client.stream(
        "POST",
        f"{API}/conversations/{conversation_id}/messages",
        json={"question": question, "stream": True},
    ) as response:
        assert response.status_code == 200
        raw = response.read().decode()
    events = []
    for block in raw.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def test_conversation_crud(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    first = new_conversation(client, kb_id)
    assert first["title"] == "New conversation" and first["message_count"] == 0
    second = new_conversation(client, kb_id, title="  Travel questions ")
    assert second["title"] == "Travel questions"

    listing = client.get(f"{API}/knowledge-bases/{kb_id}/conversations?limit=1").json()
    assert listing["total"] == 2 and len(listing["items"]) == 1
    assert listing["items"][0]["id"] == second["id"]  # most recently updated first

    renamed = client.patch(f"{API}/conversations/{first['id']}", json={"title": "Leave"}).json()
    assert renamed["title"] == "Leave"
    assert client.delete(f"{API}/conversations/{first['id']}").status_code == 204
    assert client.get(f"{API}/conversations/{first['id']}").status_code == 404
    assert client.get(f"{API}/knowledge-bases/{kb_id}/conversations").json()["total"] == 1

    assert client.post(f"{API}/knowledge-bases/nope/conversations", json={}).status_code == 404
    assert client.get(f"{API}/knowledge-bases/nope/conversations").status_code == 404
    for bad in ({"title": ""}, {"title": "x" * 201}):
        assert client.patch(f"{API}/conversations/{second['id']}", json=bad).status_code == 422


def test_turns_are_persisted_with_their_answers(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    turn = say(client, conversation["id"], "How many vacation days do employees receive?")
    assert turn["status"] == "answered" and turn["citations"] == [1]
    assert turn["rewrite"] == {
        "original_question": "How many vacation days do employees receive?",
        "standalone_question": "How many vacation days do employees receive?",
        "rewritten": False,
        "reason": "no_history",
        "duration_ms": 0.0,
    }
    assert turn["conversation_id"] == conversation["id"]

    detail = client.get(f"{API}/conversations/{conversation['id']}").json()
    assert detail["title"] == "How many vacation days do employees receive?"
    assert detail["message_count"] == 2
    user, assistant = detail["messages"]
    assert (user["role"], user["position"], user["id"]) == ("user", 0, turn["user_message_id"])
    assert user["standalone_question"] is None
    assert (assistant["role"], assistant["status"]) == ("assistant", "answered")
    assert assistant["content"] == turn["answer"]
    # The stored snapshot is the full answer, sources included.
    assert assistant["answer"]["sources"][0]["text"] == turn["sources"][0]["text"]
    assert assistant["answer"]["assistant_message_id"] == assistant["id"]


def test_follow_ups_are_rewritten_with_the_history(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    say(client, conversation["id"], "How many vacation days do employees receive?")

    follow_up = say(client, conversation["id"], "Do they carry over?")
    rewrite = follow_up["rewrite"]
    assert rewrite["rewritten"] is True and rewrite["reason"] == "follow_up"
    assert rewrite["standalone_question"] == (
        "Do they carry over regarding How many vacation days do employees receive?"
    )
    assert "rewrite" in follow_up["timings_ms"]
    # The rewriter saw the previous exchange (citations stripped).
    rewrite_call = llm(app).rewrite_calls()[-1]
    assert "User: How many vacation days do employees receive?" in rewrite_call[1].content
    assert "[Source" not in rewrite_call[1].content
    # Retrieval and the answer used the standalone question.
    answer_prompt = llm(app).answer_calls()[-1][1].content
    assert answer_prompt.endswith("Question: " + rewrite["standalone_question"])
    assert follow_up["question"] == "Do they carry over?"

    messages = client.get(f"{API}/conversations/{conversation['id']}").json()["messages"]
    assert messages[2]["content"] == "Do they carry over?"
    assert messages[2]["standalone_question"] == rewrite["standalone_question"]

    # A standalone question skips the rewrite in auto mode; "always" forces it.
    rewrites = len(llm(app).rewrite_calls())
    plain = say(client, conversation["id"], "What is the hotel reimbursement limit per night?")
    assert plain["rewrite"]["reason"] == "looks_standalone"
    forced = say(client, conversation["id"], "What is the hotel limit?", rewrite="always")
    assert forced["rewrite"]["rewritten"] and len(llm(app).rewrite_calls()) == rewrites + 1
    never = say(client, conversation["id"], "And why?", rewrite="never")
    assert never["rewrite"]["reason"] == "disabled"


def test_refusals_are_stored_and_kept_in_history(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    refused = say(client, conversation["id"], "Quantum chromodynamics lattice")
    assert refused["status"] == "refused" and refused["answer"] == NO_ANSWER
    say(client, conversation["id"], "Why is that?")
    assert (
        "Assistant: (no answer found in the documents)" in llm(app).rewrite_calls()[-1][1].content
    )
    statuses = [
        m["status"]
        for m in client.get(f"{API}/conversations/{conversation['id']}").json()["messages"]
    ]
    assert statuses == [None, "refused", None, statuses[3]]


def test_streamed_turn_is_persisted(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    events = stream(client, conversation["id"], "How are hotels reimbursed?")
    names = [name for name, _ in events]
    assert names[:2] == ["turn", "sources"] and names[-1] == "done"
    turn, done = events[0][1], events[-1][1]
    assert turn["rewrite"]["reason"] == "no_history"
    tokens = "".join(data["text"] for name, data in events if name == "token")
    assert tokens == done["answer"]
    stored = client.get(f"{API}/conversations/{conversation['id']}").json()["messages"][1]
    assert stored["id"] == turn["assistant_message_id"] and stored["status"] == "answered"
    assert stored["content"] == done["answer"]


def test_failed_turns_are_recorded_and_left_out_of_history(
    client: TestClient, app: FastAPI
) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    llm(app).fail_stream = True
    response = client.post(
        f"{API}/conversations/{conversation['id']}/messages",
        json={"question": "How many vacation days?"},
    )
    assert response.status_code == 503
    events = stream(client, conversation["id"], "How many vacation days?")
    assert events[-1][0] == "error" and events[-1][1]["error"]["code"] == "llm_unavailable"
    messages = client.get(f"{API}/conversations/{conversation['id']}").json()["messages"]
    failed = [m for m in messages if m["role"] == "assistant"]
    assert [m["status"] for m in failed] == ["failed", "failed"]
    assert failed[0]["answer"]["error"]["code"] == "llm_unavailable"

    llm(app).fail_stream = False
    after = say(client, conversation["id"], "Why did that fail?")
    assert after["rewrite"]["reason"] == "no_history"  # failed turns are not history


def test_llm_down_before_the_turn_stores_nothing(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    llm(app).fail_tokenize = True
    response = client.post(
        f"{API}/conversations/{conversation['id']}/messages",
        json={"question": "How many vacation days?"},
    )
    assert response.status_code == 503
    assert client.get(f"{API}/conversations/{conversation['id']}").json()["messages"] == []


def test_one_answer_at_a_time_per_conversation(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    say(client, conversation["id"], "How many vacation days do employees receive?")
    with app.state.session_factory() as session:
        session.execute(update(Message).where(Message.role == "assistant").values(status="pending"))
        session.commit()
    response = client.post(
        f"{API}/conversations/{conversation['id']}/messages",
        json={"question": "Next question here?"},
    )
    assert response.status_code == 409 and response.json()["error"]["code"] == "conflict"

    # A pending answer older than the busy timeout is from a crashed request: not busy.
    with app.state.session_factory() as session:
        session.execute(update(Message).values(created_at=utcnow() - timedelta(hours=1)))
        session.commit()
    assert say(client, conversation["id"], "How are hotels reimbursed?")["status"] == "answered"


def test_pending_answers_are_marked_failed_at_startup(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    say(client, conversation["id"], "How many vacation days do employees receive?")
    with app.state.session_factory() as session:
        session.execute(update(Message).where(Message.role == "assistant").values(status="pending"))
        session.commit()
    assert app.state.conversation_service.recover_pending() == 1
    stored = client.get(f"{API}/conversations/{conversation['id']}").json()["messages"][1]
    assert stored["status"] == "failed" and stored["answer"] == {"error": {"code": "interrupted"}}


def test_deleting_the_knowledge_base_deletes_its_conversations(
    client: TestClient, app: FastAPI
) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    say(client, conversation["id"], "How many vacation days do employees receive?")
    assert client.delete(f"{API}/knowledge-bases/{kb_id}").status_code == 204
    assert client.get(f"{API}/conversations/{conversation['id']}").status_code == 404
    with app.state.session_factory() as session:
        assert session.query(Message).count() == 0


def test_turn_validation(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    url = f"{API}/conversations/{conversation['id']}/messages"
    assert client.post(url, json={"question": " "}).status_code == 422
    assert client.post(url, json={"question": "x", "rewrite": "sometimes"}).status_code == 422
    assert (
        client.post(f"{API}/conversations/nope/messages", json={"question": "x"}).status_code == 404
    )


def test_client_disconnect_mid_answer_marks_the_turn_failed(
    client: TestClient, app: FastAPI
) -> None:
    from app.api.conversations import _turn_stream

    kb_id = setup_kb(client, app)
    conversation = new_conversation(client, kb_id)
    service = app.state.conversation_service
    turn = service.start_turn(conversation["id"], "How many vacation days do employees receive?")
    events = _turn_stream(service, turn, "req-1")
    assert next(events).startswith("event: turn")
    assert next(events).startswith("event: sources")
    events.close()  # what Starlette does when the client goes away
    stored = client.get(f"{API}/conversations/{conversation['id']}").json()["messages"][1]
    assert stored["status"] == "failed"
    assert stored["answer"]["error"]["code"] == "cancelled"
