"""Retrieval modes, fusion and reranking through the HTTP API (model-free fakes)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import ModelSettings, Settings
from app.main import create_app
from tests.fakes import HashingEmbedder, OverlapReranker, make_test_chunker

pytestmark = pytest.mark.integration

API = "/api/v1"

HANDBOOK = (
    b"# Handbook\n\n## Hardware\n\nOrder replacement part XK-4471 for broken docking stations. "
    b"Docking stations connect monitors.\n\n## Travel\n\nBook flights through the travel portal. "
    b"Hotels are reimbursed up to the policy limit.\n\n## Security\n\nPasswords rotate every "
    b"ninety days. Laptops use disk encryption.\n"
)


def setup_kb(client: TestClient, app: FastAPI) -> str:
    kb = client.post(
        f"{API}/knowledge-bases",
        json={
            "name": "Handbook",
            "chunking": {
                "chunk_size": 32,
                "chunk_overlap": 0,
                "min_chunk_size": 4,
                "max_chunk_size": 64,
            },
        },
    ).json()
    response = client.post(
        f"{API}/knowledge-bases/{kb['id']}/documents",
        files=[("files", ("handbook.md", HANDBOOK, "text/markdown"))],
    )
    assert response.status_code == 202
    assert app.state.ingestion_worker.wait_until_idle(15)
    kb_id: str = kb["id"]
    return kb_id


def search(client: TestClient, kb_id: str, **body: Any) -> dict[str, Any]:
    response = client.post(f"{API}/knowledge-bases/{kb_id}/search", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def sections(body: dict[str, Any]) -> list[str]:
    return [hit["section_path"][-1] for hit in body["hits"]]


def test_keyword_mode_uses_bm25_only(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = search(client, kb_id, query="XK-4471", mode="keyword", rerank=False)
    assert body["mode"] == "keyword" and body["embedding_model"] is None
    assert "embed_query" not in body["timings_ms"]  # no embedding model needed
    assert sections(body) == ["Hardware"]
    hit = body["hits"][0]
    assert hit["keyword_rank"] == 1 and hit["score"] == hit["keyword_score"] > 0
    assert hit["dense_score"] is None and hit["fusion_score"] is None


def test_dense_mode_uses_embeddings_only(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = search(client, kb_id, query="docking stations monitors", mode="dense", rerank=False)
    assert "keyword_search" not in body["timings_ms"]
    assert sections(body)[0] == "Hardware"
    hit = body["hits"][0]
    assert hit["score"] == hit["dense_score"] and hit["keyword_rank"] is None
    assert body["candidates"]["keyword"] == 0


def test_hybrid_fuses_both_retrievers(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = search(client, kb_id, query="passwords rotate", mode="hybrid", rerank=False)
    top = body["hits"][0]
    assert sections(body)[0] == "Security"
    assert top["dense_rank"] == 1 and top["keyword_rank"] == 1
    assert top["score"] == top["fusion_score"] == pytest.approx(2 / 61, abs=1e-6)
    assert body["reranked"] is False and top["rerank_score"] is None
    assert body["candidates"]["fused"] >= body["candidates"]["keyword"]
    scores = [hit["score"] for hit in body["hits"]]
    assert scores == sorted(scores, reverse=True)


def test_reranking_reorders_by_cross_encoder_score(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    reranker: OverlapReranker = app.state.retrieval_service.reranker  # type: ignore[assignment]
    body = search(client, kb_id, query="travel hotels reimbursed", top_k=3)
    assert body["reranked"] is True and body["reranker_model"] == "test-overlap"
    assert sections(body)[0] == "Travel"
    rerank_scores = [hit["rerank_score"] for hit in body["hits"]]
    assert rerank_scores == sorted(rerank_scores, reverse=True)
    assert all(hit["score"] == hit["rerank_score"] for hit in body["hits"])
    assert body["hits"][0]["rerank_score"] == 1.0  # every query word present
    # The reranker sees the same contextual text that was embedded.
    query, passages = reranker.calls[-1]
    assert query == "travel hotels reimbursed"
    assert any(p.startswith("Handbook > Travel\n\n") for p in passages)
    assert body["candidates"]["reranked"] == len(passages)


def test_rerank_window_is_at_least_top_k(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    app.state.retrieval_service._settings.rerank_candidates = 1
    body = search(client, kb_id, query="days", top_k=3, mode="dense")
    assert body["candidates"]["reranked"] == len(body["hits"]) == 3


def test_search_rejects_unknown_mode(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    response = client.post(
        f"{API}/knowledge-bases/{kb_id}/search", json={"query": "x", "mode": "magic"}
    )
    assert response.status_code == 422


def test_no_candidates_skips_reranking(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    body = search(client, kb_id, query="the of and", mode="keyword")
    assert body["hits"] == [] and body["reranked"] is False


def test_missing_reranker_model_is_a_clear_error(settings: Settings, tmp_path: Path) -> None:
    no_models = settings.model_copy(update={"models": ModelSettings(models_dir=tmp_path / "none")})
    embedder = HashingEmbedder()
    app = create_app(no_models, chunker=make_test_chunker(embedder), embedder=embedder)
    with TestClient(app) as client:
        kb_id = setup_kb(client, app)
        response = client.post(f"{API}/knowledge-bases/{kb_id}/search", json={"query": "passwords"})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "model_not_available"
        # Without reranking the same search works.
        assert search(client, kb_id, query="passwords", rerank=False)["hits"]


def test_hits_report_their_position_before_reranking(client: TestClient, app: FastAPI) -> None:
    kb_id = setup_kb(client, app)
    reranked = search(client, kb_id, query="travel hotels reimbursed", top_k=5)
    plain = search(client, kb_id, query="travel hotels reimbursed", top_k=5, rerank=False)
    order_before = [h["chunk_id"] for h in plain["hits"]]
    for hit in reranked["hits"]:
        assert order_before.index(hit["chunk_id"]) + 1 == hit["pre_rerank_rank"]
    assert [h["pre_rerank_rank"] for h in plain["hits"]] == [h["rank"] for h in plain["hits"]]
