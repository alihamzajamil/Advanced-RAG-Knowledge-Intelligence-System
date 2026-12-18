"""Client disconnects mid-stream, against a real uvicorn server.

TestClient runs the app in-process and cannot drop a connection the way a browser's Stop
button does, so this starts uvicorn on a free port and talks to it over HTTP.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator, Sequence
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from app.core.config import Settings
from app.main import create_app
from app.services.llm.client import ChatMessage, StreamEvent
from tests.fakes import ExtractiveLLM, HashingEmbedder, OverlapReranker, make_test_chunker
from tests.integration.test_answers_api import CHUNKING, HANDBOOK

pytestmark = pytest.mark.integration

LONG_REPLY = " ".join(["Annual leave is twenty five days [Source 1]."] * 40)  # ~320 tokens


class SlowLLM(ExtractiveLLM):
    """Streams one token every 20 ms and records whether a stream was closed before its end."""

    def __init__(self) -> None:
        super().__init__()
        self.abandoned = threading.Event()

    def stream_chat(
        self, messages: Sequence[ChatMessage], *, max_tokens: int, temperature: float
    ) -> Iterator[StreamEvent]:
        finished = False
        try:
            for event in super().stream_chat(
                messages, max_tokens=max_tokens, temperature=temperature
            ):
                time.sleep(0.02)
                yield event
            finished = True
        finally:
            if not finished:  # closed early: the HTTP request to llama-server would be closed
                self.abandoned.set()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture
def server(settings: Settings) -> Iterator[tuple[FastAPI, SlowLLM, httpx.Client]]:
    embedder = HashingEmbedder()
    llm = SlowLLM()
    app = create_app(
        settings,
        chunker=make_test_chunker(embedder),
        embedder=embedder,
        reranker=OverlapReranker(),
        llm=llm,
    )
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    uv = uvicorn.Server(config)
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not uv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1", timeout=10) as client:
            yield app, llm, client
    finally:
        uv.should_exit = True
        thread.join(10)


def _setup(app: FastAPI, client: httpx.Client) -> str:
    kb = client.post("/knowledge-bases", json={"name": "HR", "chunking": CHUNKING}).json()
    response = client.post(
        f"/knowledge-bases/{kb['id']}/documents",
        files=[("files", ("handbook.md", HANDBOOK, "text/markdown"))],
    )
    assert response.status_code == 202
    assert app.state.ingestion_worker.wait_until_idle(15)
    kb_id: str = kb["id"]
    return kb_id


def _read_until_token(client: httpx.Client, url: str, body: dict[str, Any]) -> None:
    """Start a streamed answer, read until the first token, then drop the connection."""
    with client.stream("POST", url, json={**body, "stream": True}) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line == "event: token":
                return
    pytest.fail("no token event")


def _wait_for(predicate: Any, timeout: float = 5.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    return predicate()


def _last_trace(client: httpx.Client, kind: str) -> dict[str, Any] | None:
    items = client.get("/observability/traces", params={"kind": kind, "limit": 1}).json()["items"]
    return items[0] if items else None


def test_disconnect_stops_a_conversation_turn(
    server: tuple[FastAPI, SlowLLM, httpx.Client],
) -> None:
    app, llm, client = server
    kb_id = _setup(app, client)
    conversation = client.post(f"/knowledge-bases/{kb_id}/conversations", json={}).json()
    llm.reply = LONG_REPLY  # ~6 s to generate in full

    started = time.monotonic()
    _read_until_token(
        client, f"/conversations/{conversation['id']}/messages", {"question": "How much leave?"}
    )

    # Generation stops promptly instead of running to the end...
    assert llm.abandoned.wait(3), "the LLM stream was not closed after the disconnect"

    # ...and the turn is stored as cancelled rather than left pending.
    def assistant() -> dict[str, Any] | None:
        messages = client.get(f"/conversations/{conversation['id']}").json()["messages"]
        message: dict[str, Any] = messages[-1]
        return message if message["status"] != "pending" else None

    stored = _wait_for(assistant)
    assert stored is not None, "the turn was left pending"
    assert stored["status"] == "failed"
    assert stored["answer"]["error"]["code"] == "cancelled"
    trace = _wait_for(lambda: _last_trace(client, "conversation_turn"))
    assert trace is not None and trace["status"] == "cancelled"
    assert time.monotonic() - started < 5

    # The conversation is usable again straight away.
    llm.reply = "Twenty five days [Source 1]."
    response = client.post(
        f"/conversations/{conversation['id']}/messages", json={"question": "How much leave?"}
    )
    assert response.status_code == 200 and response.json()["status"] == "answered"


def test_disconnect_stops_a_streamed_ask(server: tuple[FastAPI, SlowLLM, httpx.Client]) -> None:
    app, llm, client = server
    kb_id = _setup(app, client)
    llm.reply = LONG_REPLY

    _read_until_token(client, f"/knowledge-bases/{kb_id}/ask", {"question": "How much leave?"})

    assert llm.abandoned.wait(3), "the LLM stream was not closed after the disconnect"
    trace = _wait_for(lambda: _last_trace(client, "answer"))
    assert trace is not None and trace["status"] == "cancelled"


def test_a_complete_stream_is_recorded_as_answered(
    server: tuple[FastAPI, SlowLLM, httpx.Client],
) -> None:
    app, llm, client = server
    kb_id = _setup(app, client)
    with client.stream(
        "POST",
        f"/knowledge-bases/{kb_id}/ask",
        json={"question": "How much leave?", "stream": True},
    ) as response:
        events = [line for line in response.iter_lines() if line.startswith("event: ")]
    assert events[-1] == "event: done"
    assert not llm.abandoned.is_set()
    trace = _wait_for(lambda: _last_trace(client, "answer"))
    assert trace is not None and trace["status"] == "answered"
