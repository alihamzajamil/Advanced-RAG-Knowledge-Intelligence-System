"""Grounded answers from the real local LLM (run locally: -m models, with llama-server up).

Only stable properties are asserted (the right fact and a citation, refusals), never exact
wording: the model's phrasing can change with the llama.cpp build or quantization.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import GenerationSettings, Settings
from app.services.models import ModelNotAvailableError, local_model_dir

pytestmark = pytest.mark.models

HANDBOOK = (
    b"# Handbook\n\n## Leave\n\nEach employee is entitled to twenty five days of paid annual "
    b"leave. Unused leave expires at the end of March.\n\n## Travel\n\nHotels are reimbursed up "
    b"to 180 dollars per night in all cities.\n\n## Hardware\n\nOrder replacement part XK-4471 "
    b"for broken docking stations.\n"
)


@pytest.fixture(scope="module")
def real_settings() -> Settings:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    try:
        local_model_dir(settings.embedding.model_name, settings.models.hf_dir)
        local_model_dir(settings.retrieval.reranker_model, settings.models.hf_dir)
    except ModelNotAvailableError:
        pytest.skip("embedding or reranker model not downloaded")
    try:
        httpx.get(f"{str(settings.llm.base_url).rstrip('/')}/health", timeout=2).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("llama-server is not running (scripts/run_llama_server.sh)")
    return settings


def test_real_llm_answers_with_citations_and_refuses(
    real_settings: Settings, settings: Settings
) -> None:
    from app.main import create_app

    app = create_app(
        settings.model_copy(
            update={
                "models": real_settings.models,
                "llm": real_settings.llm,
                "generation": GenerationSettings(temperature=0.0),
            }
        )
    )
    with TestClient(app) as client:
        kb = client.post("/api/v1/knowledge-bases", json={"name": "Real"}).json()
        client.post(
            f"/api/v1/knowledge-bases/{kb['id']}/documents",
            files=[("files", ("handbook.md", HANDBOOK, "text/markdown"))],
        )
        assert app.state.ingestion_worker.wait_until_idle(120)

        def ask(question: str) -> dict[str, Any]:
            response = client.post(
                f"/api/v1/knowledge-bases/{kb['id']}/ask", json={"question": question}
            )
            assert response.status_code == 200, response.text
            body: dict[str, Any] = response.json()
            return body

        hotels = ask("What is the hotel limit per night?")
        assert hotels["status"] == "answered" and "180" in hotels["answer"]
        assert hotels["citations"] and hotels["grounding"]["status"] != "ungrounded"
        assert hotels["grounding"]["unsupported_numbers"] == []

        # On topic but not in the text: retrieval passes the gate, the model declines.
        absent = ask("Which supplier makes the XK-4471 part?")
        assert absent["status"] == "refused", absent["answer"]
        assert absent["refusal_reason"] == "model_declined"

        off_topic = ask("What is the capital of France?")
        assert off_topic["refusal_reason"] == "insufficient_evidence"
        assert off_topic["llm"] is None
