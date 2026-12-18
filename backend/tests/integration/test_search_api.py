"""Indexing and dense search through the HTTP API (hashing embedder, embedded Qdrant)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.models.document import Document
from app.services.vectorstore.qdrant import ChunkPoint, VectorStoreError
from tests.chunking import words

pytestmark = pytest.mark.integration

API = "/api/v1"

LEAVE = (
    b"# Leave Policy\n\nEmployees receive twenty five vacation days. Vacation days carry over "
    b"for one year. Sick leave is unlimited with a doctor note.\n"
)
SECURITY = (
    b"# Security Policy\n\nLaptops require disk encryption. Passwords rotate every ninety "
    b"days. Report phishing emails to the security team.\n"
)


def wait(app: FastAPI) -> None:
    assert app.state.ingestion_worker.wait_until_idle(15), "ingestion did not finish"


def create_kb(client: TestClient, name: str = "Policies") -> str:
    response = client.post(f"{API}/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    kb_id: str = response.json()["id"]
    return kb_id


def upload(client: TestClient, app: FastAPI, kb_id: str, *files: tuple[str, bytes]) -> list[str]:
    response = client.post(
        f"{API}/knowledge-bases/{kb_id}/documents",
        files=[("files", (name, data, "application/octet-stream")) for name, data in files],
    )
    assert response.status_code == 202, response.text
    wait(app)
    return [doc["id"] for doc in response.json()["documents"]]


def search(client: TestClient, kb_id: str, query: str, **extra: Any) -> dict[str, Any]:
    response = client.post(f"{API}/knowledge-bases/{kb_id}/search", json={"query": query, **extra})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_processing_indexes_every_chunk_and_records_stats(client: TestClient, app: FastAPI) -> None:
    kb_id = create_kb(client)
    (doc_id,) = upload(client, app, kb_id, ("leave.md", LEAVE))
    document = client.get(f"{API}/documents/{doc_id}").json()
    assert document["status"] == "ready"
    assert document["embedding_model"] == "BAAI/bge-small-en-v1.5"
    stats = document["processing_stats"]
    assert {"extract_ms", "chunk_ms", "embed_ms", "index_ms"} <= set(stats)
    assert stats["chunks"] == document["chunk_count"]
    assert stats["embedding_cache_misses"] == document["chunk_count"]

    kb = client.get(f"{API}/knowledge-bases/{kb_id}").json()
    assert kb["indexed_chunk_count"] == document["chunk_count"]
    assert kb["embedding_model"] == "BAAI/bge-small-en-v1.5"


def test_search_returns_the_relevant_document_with_citation_data(
    client: TestClient, app: FastAPI
) -> None:
    kb_id = create_kb(client)
    leave_id, security_id = upload(
        client, app, kb_id, ("leave.md", LEAVE), ("security.md", SECURITY)
    )
    body = search(client, kb_id, "how often do passwords rotate", top_k=5)
    assert body["mode"] == "hybrid" and body["reranked"] is True  # server defaults
    assert set(body["timings_ms"]) == {
        "embed_query",
        "dense_search",
        "keyword_search",
        "resolve",
        "rerank",
    }
    top = body["hits"][0]
    assert top["document_id"] == security_id
    assert top["filename"] == "security.md"
    assert top["title"] == "Security Policy"
    assert top["section_path"] == ["Security Policy"]
    assert top["page_start"] is None and "Passwords rotate" in top["text"]
    assert [hit["rank"] for hit in body["hits"]] == list(range(1, len(body["hits"]) + 1))
    scores = [hit["score"] for hit in body["hits"]]
    assert scores == sorted(scores, reverse=True)

    only_leave = search(client, kb_id, "passwords", document_ids=[leave_id])
    assert {hit["document_id"] for hit in only_leave["hits"]} == {leave_id}


def test_search_is_scoped_to_the_knowledge_base(client: TestClient, app: FastAPI) -> None:
    first = create_kb(client, "First")
    second = create_kb(client, "Second")
    upload(client, app, first, ("leave.md", LEAVE))
    assert search(client, second, "vacation days")["hits"] == []
    assert search(client, first, "vacation days")["hits"]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"query": "   "}, 422),
        ({"query": "x", "top_k": 0}, 422),
        ({"query": "x", "top_k": 51}, 422),
    ],
)
def test_search_validates_input(client: TestClient, body: dict[str, Any], status: int) -> None:
    kb_id = create_kb(client)
    assert client.post(f"{API}/knowledge-bases/{kb_id}/search", json=body).status_code == status


def test_search_unknown_knowledge_base_is_404(client: TestClient) -> None:
    response = client.post(f"{API}/knowledge-bases/nope/search", json={"query": "x"})
    assert response.status_code == 404


def test_reprocessing_replaces_vectors_and_reuses_cached_embeddings(
    client: TestClient, app: FastAPI
) -> None:
    kb_id = create_kb(client)
    (doc_id,) = upload(client, app, kb_id, ("leave.md", LEAVE))
    before = search(client, kb_id, "vacation days")["hits"]
    chunk_count = client.get(f"{API}/documents/{doc_id}").json()["chunk_count"]

    assert client.post(f"{API}/documents/{doc_id}/reprocess").status_code == 202
    wait(app)
    document = client.get(f"{API}/documents/{doc_id}").json()
    assert document["processing_stats"]["embedding_cache_hits"] == chunk_count
    assert document["processing_stats"]["embedding_cache_misses"] == 0

    after = search(client, kb_id, "vacation days")["hits"]
    assert [h["text"] for h in after] == [h["text"] for h in before]
    assert {h["chunk_id"] for h in after}.isdisjoint({h["chunk_id"] for h in before})
    assert app.state.vector_store.count(document_id=doc_id) == chunk_count  # old ones removed


def test_deleting_documents_and_knowledge_bases_removes_vectors(
    client: TestClient, app: FastAPI
) -> None:
    store = app.state.vector_store
    kb_id = create_kb(client)
    leave_id, _ = upload(client, app, kb_id, ("leave.md", LEAVE), ("security.md", SECURITY))
    assert store.count(document_id=leave_id) > 0
    assert client.delete(f"{API}/documents/{leave_id}").status_code == 204
    assert store.count(document_id=leave_id) == 0
    assert store.count(knowledge_base_id=kb_id) > 0
    assert client.delete(f"{API}/knowledge-bases/{kb_id}").status_code == 204
    assert store.count(knowledge_base_id=kb_id) == 0


def test_search_ignores_orphan_vectors(client: TestClient, app: FastAPI) -> None:
    """Vectors without a database chunk (e.g. a crash between writes) never surface."""
    kb_id = create_kb(client)
    (doc_id,) = upload(client, app, kb_id, ("leave.md", LEAVE))
    query_vector = app.state.indexer.embedder.embed(["vacation days"], kind="query")[0]
    app.state.vector_store.upsert([ChunkPoint("f" * 32, doc_id, kb_id, query_vector)])
    hits = search(client, kb_id, "vacation days")["hits"]
    assert hits and all(hit["chunk_id"] != "f" * 32 for hit in hits)


def test_vector_store_failure_fails_the_document(
    client: TestClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(points: object) -> None:
        raise VectorStoreError("The vector store failed during 'upsert': ConnectionError.")

    monkeypatch.setattr(app.state.vector_store, "upsert", broken)
    kb_id = create_kb(client)
    (doc_id,) = upload(client, app, kb_id, ("leave.md", LEAVE))
    document = client.get(f"{API}/documents/{doc_id}").json()
    assert document["status"] == "failed"
    assert document["error_code"] == "vector_store_unavailable"
    assert client.get(f"{API}/documents/{doc_id}/chunks").json()["total"] == 0


def test_documents_from_another_embedding_model_are_stale(client: TestClient, app: FastAPI) -> None:
    kb_id = create_kb(client)
    (doc_id,) = upload(client, app, kb_id, ("leave.md", LEAVE))
    with app.state.session_factory() as session:
        session.execute(
            update(Document).where(Document.id == doc_id).values(embedding_model="old/model")
        )
        session.commit()
    assert client.get(f"{API}/knowledge-bases/{kb_id}").json()["stale_document_count"] == 1
    queued = client.post(f"{API}/knowledge-bases/{kb_id}/reprocess").json()
    assert queued == {"queued_document_ids": [doc_id]}
    wait(app)
    assert client.get(f"{API}/knowledge-bases/{kb_id}").json()["stale_document_count"] == 0


def test_document_with_many_sections_is_fully_indexed(client: TestClient, app: FastAPI) -> None:
    sections = "\n\n".join(f"## Part {i}\n\n{words(60, f'topic{i}')}" for i in range(40))
    kb_id = create_kb(client)
    (doc_id,) = upload(client, app, kb_id, ("big.md", f"# Big\n\n{sections}\n".encode()))
    count = client.get(f"{API}/documents/{doc_id}").json()["chunk_count"]
    assert count >= 40
    assert app.state.vector_store.count(document_id=doc_id) == count


def test_readiness_reports_vector_store(client: TestClient) -> None:
    body = client.get(f"{API}/health/ready").json()
    assert body["checks"]["vector_store"]["status"] == "ok"


def test_readiness_is_unavailable_without_vector_store(
    client: TestClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app.state.vector_store, "health", lambda: (False, "ConnectionError"))
    response = client.get(f"{API}/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["vector_store"] == {
        "status": "unavailable",
        "latency_ms": response.json()["checks"]["vector_store"]["latency_ms"],
        "detail": "ConnectionError",
    }


def test_documents_indexed_with_an_older_input_format_are_stale(
    client: TestClient, app: FastAPI
) -> None:
    kb_id = create_kb(client)
    (doc_id,) = upload(client, app, kb_id, ("leave.md", LEAVE))
    with app.state.session_factory() as session:
        document = session.get(Document, doc_id)
        assert document is not None and document.processing_stats is not None
        document.processing_stats = {**document.processing_stats, "index_version": 1}
        session.commit()
    assert client.get(f"{API}/knowledge-bases/{kb_id}").json()["stale_document_count"] == 1
