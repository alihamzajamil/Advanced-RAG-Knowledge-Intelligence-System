"""Qdrant vector store, embedded mode always; a real server when RAG_TEST_QDRANT_URL is set (CI)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from app.core.config import VectorStoreSettings
from app.database.types import new_id
from app.services.vectorstore.qdrant import (
    ChunkPoint,
    EmbeddingDimensionMismatchError,
    QdrantVectorStore,
    VectorStoreError,
    collection_name,
)

SERVER_URL = os.environ.get("RAG_TEST_QDRANT_URL")


@pytest.fixture(params=["embedded", "server"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[QdrantVectorStore]:
    if request.param == "server":
        if not SERVER_URL:
            pytest.skip("RAG_TEST_QDRANT_URL not set")
        # A unique collection per test keeps server runs isolated.
        settings = VectorStoreSettings(url=SERVER_URL, collection_prefix=f"t{new_id()[:12]}")
        instance = QdrantVectorStore(settings, model_name="test-model")
    else:
        instance = QdrantVectorStore(
            VectorStoreSettings(), model_name="test-model", local_path=tmp_path / "qdrant"
        )
    yield instance
    if request.param == "server":
        instance._client.delete_collection(instance.collection)
    instance.close()


def unit(*values: float) -> np.ndarray:
    vector = np.array(values, dtype=np.float32)
    return vector / np.linalg.norm(vector)


def point(kb: str, doc: str, *values: float) -> ChunkPoint:
    return ChunkPoint(new_id(), doc, kb, unit(*values))


def test_collection_name_is_per_model_and_safe() -> None:
    assert (
        collection_name("rag_chunks", "BAAI/bge-small-en-v1.5")
        == "rag_chunks__baai-bge-small-en-v1-5"
    )


def test_search_ranks_by_cosine_and_filters_by_knowledge_base(store: QdrantVectorStore) -> None:
    near = point("kb1", "d1", 1, 0, 0)
    far = point("kb1", "d1", 0, 1, 0)
    other_kb = point("kb2", "d2", 1, 0, 0)
    store.upsert([near, far, other_kb])

    hits = store.search(unit(1, 0.1, 0), knowledge_base_ids=["kb1"], limit=5)
    assert [h.chunk_id for h in hits] == [near.chunk_id, far.chunk_id]
    assert hits[0].score == pytest.approx(float(unit(1, 0.1, 0) @ near.vector), abs=1e-5)
    assert hits[0].document_id == "d1"

    both = store.search(unit(1, 0, 0), knowledge_base_ids=["kb1", "kb2"], limit=5)
    assert {h.chunk_id for h in both} == {near.chunk_id, far.chunk_id, other_kb.chunk_id}


def test_search_filters_by_document(store: QdrantVectorStore) -> None:
    a = point("kb", "a", 1, 0, 0)
    b = point("kb", "b", 1, 0, 0)
    store.upsert([a, b])
    hits = store.search(unit(1, 0, 0), knowledge_base_ids=["kb"], document_ids=["b"], limit=5)
    assert [h.chunk_id for h in hits] == [b.chunk_id]


def test_delete_document_except_keeps_current_generation(store: QdrantVectorStore) -> None:
    old = [point("kb", "d", 1, 0, 0), point("kb", "d", 0, 1, 0)]
    other = point("kb", "other", 1, 1, 0)
    store.upsert([*old, other])
    new = [point("kb", "d", 0, 0, 1)]
    store.upsert(new)
    assert store.count(document_id="d") == 3  # both generations until cleanup

    store.delete_document_except("d", [new[0].chunk_id])
    assert store.count(document_id="d") == 1
    assert store.count(document_id="other") == 1
    store.delete_document_except("d", [])
    assert store.count(document_id="d") == 0


def test_delete_knowledge_base(store: QdrantVectorStore) -> None:
    store.upsert([point("kb1", "a", 1, 0, 0), point("kb2", "b", 1, 0, 0)])
    store.delete_knowledge_base("kb1")
    assert store.count(knowledge_base_id="kb1") == 0
    assert store.count(knowledge_base_id="kb2") == 1
    assert store.count() == 1


def test_operations_before_any_vector_is_stored(store: QdrantVectorStore) -> None:
    assert store.search(unit(1, 0, 0), knowledge_base_ids=["kb"], limit=3) == []
    assert store.count() == 0
    store.delete_document_except("d", [])
    store.delete_knowledge_base("kb")
    store.upsert([])
    assert store.health() == (True, None)


def test_dimension_mismatch_is_a_clear_error(store: QdrantVectorStore) -> None:
    store.upsert([point("kb", "d", 1, 0, 0)])
    fresh = QdrantVectorStore.__new__(QdrantVectorStore)  # same collection, new process state
    fresh.__dict__.update(store.__dict__, _dimension=None)
    with pytest.raises(EmbeddingDimensionMismatchError, match="3-dimensional"):
        fresh.upsert([point("kb", "d", 1, 0, 0, 0)])


def test_client_failures_become_vector_store_errors(
    store: QdrantVectorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise ConnectionError("refused")

    monkeypatch.setattr(store._client, "get_collections", broken)
    monkeypatch.setattr(store._client, "collection_exists", broken)
    ok, detail = store.health()
    assert not ok and detail is not None and "ConnectionError" in detail
    with pytest.raises(VectorStoreError, match="search"):
        store.search(unit(1, 0, 0), knowledge_base_ids=["kb"], limit=1)


def test_embedded_mode_requires_a_path() -> None:
    with pytest.raises(ValueError, match="local_path"):
        QdrantVectorStore(VectorStoreSettings(), model_name="m")


def test_upsert_splits_into_batches(tmp_path: Path) -> None:
    store = QdrantVectorStore(
        VectorStoreSettings(upsert_batch_size=2), model_name="m", local_path=tmp_path / "q"
    )
    calls: list[int] = []
    original = store._client.upsert

    def counting(collection: str, points: list[object], **kwargs: object) -> object:
        calls.append(len(points))
        return original(collection, points=points, **kwargs)  # type: ignore[arg-type]

    store._client.upsert = counting  # type: ignore[method-assign]
    store.upsert([point("kb", "d", 1, i, 0) for i in range(5)])
    assert calls == [2, 2, 1]
    assert store.count() == 5
    store.close()
