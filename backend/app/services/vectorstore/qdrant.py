"""Chunk vectors in Qdrant.

One collection per embedding model (``<prefix>__<model-slug>``): vectors of different models
are not comparable, and a model switch then never mixes them. Knowledge bases share the
collection and are separated by a payload filter (``knowledge_base_id``), so retrieval can also
search several knowledge bases at once.

The database stays the source of truth for chunk text and metadata. Qdrant stores the vector plus
the ids needed to filter and to join back. Search results are therefore re-checked against the
database by callers, and a point whose chunk no longer exists (e.g. a crash between the two
writes) is simply ignored.

Runs embedded (local files, exact search; no extra service) or against a Qdrant server (HNSW,
payload indexes). Embedded mode is not thread-safe, so every call is serialised.
"""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from qdrant_client import QdrantClient
from qdrant_client import models as qm

from app.core.config import VectorStoreSettings
from app.core.errors import ServiceUnavailableError
from app.core.logging import get_logger
from app.services.embeddings.base import Vector

logger = get_logger(__name__)


class VectorStoreError(ServiceUnavailableError):
    code = "vector_store_unavailable"


class EmbeddingDimensionMismatchError(VectorStoreError):
    code = "embedding_dimension_mismatch"


@dataclass(frozen=True)
class ChunkPoint:
    chunk_id: str
    document_id: str
    knowledge_base_id: str
    vector: Vector


@dataclass(frozen=True)
class VectorHit:
    chunk_id: str
    document_id: str
    score: float  # cosine similarity


def collection_name(prefix: str, model_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", model_name.lower()).strip("-")
    return f"{prefix}__{slug}"[:255]


def _point_id(chunk_id: str) -> str:
    # Qdrant ids are UUIDs or integers; chunk ids are uuid4 hex.
    return str(uuid.UUID(hex=chunk_id))


def _chunk_id(point_id: Any) -> str:
    return uuid.UUID(str(point_id)).hex


def _match(field: str, value: str) -> qm.FieldCondition:
    return qm.FieldCondition(key=field, match=qm.MatchValue(value=value))


class QdrantVectorStore:
    def __init__(
        self,
        settings: VectorStoreSettings,
        *,
        model_name: str,
        local_path: Path | None = None,
    ) -> None:
        self._settings = settings
        self.collection = collection_name(settings.collection_prefix, model_name)
        self.embedded = settings.url is None
        if self.embedded:
            if local_path is None:
                raise ValueError("local_path is required when no Qdrant URL is configured")
            local_path.mkdir(parents=True, exist_ok=True)
            self.location = str(local_path)
            self._client = QdrantClient(path=str(local_path))
        else:
            self.location = settings.url or ""
            self._client = QdrantClient(
                url=settings.url,
                api_key=settings.api_key.get_secret_value() if settings.api_key else None,
                timeout=int(settings.timeout_s),
            )
        self._lock = threading.RLock()
        self._dimension: int | None = None

    # --- lifecycle ----------------------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._client.close()

    def health(self) -> tuple[bool, str | None]:
        """Whether the store answers, and an error description if not."""
        try:
            with self._call("health"):
                self._client.get_collections()
        except VectorStoreError as exc:
            return False, exc.message
        return True, None

    def ensure_collection(self, dimension: int) -> None:
        """Create the collection if missing; fail clearly if it holds a different dimension."""
        if self._dimension == dimension:
            return
        with self._call("ensure_collection"):
            if self._client.collection_exists(self.collection):
                info = self._client.get_collection(self.collection)
                vectors = info.config.params.vectors
                existing = vectors.size if isinstance(vectors, qm.VectorParams) else None
                if existing != dimension:
                    raise EmbeddingDimensionMismatchError(
                        f"Collection '{self.collection}' holds {existing}-dimensional vectors, "
                        f"but the embedding model produces {dimension}."
                    )
            else:
                self._client.create_collection(
                    self.collection,
                    vectors_config=qm.VectorParams(size=dimension, distance=qm.Distance.COSINE),
                )
                if not self.embedded:  # payload indexes only exist on a server
                    for field in ("knowledge_base_id", "document_id"):
                        self._client.create_payload_index(
                            self.collection, field, qm.PayloadSchemaType.KEYWORD
                        )
                logger.info("vector_store.collection_created", collection=self.collection)
        self._dimension = dimension

    # --- writes -------------------------------------------------------------------------------

    def upsert(self, points: Sequence[ChunkPoint]) -> None:
        if not points:
            return
        self.ensure_collection(int(points[0].vector.shape[0]))
        batch_size = self._settings.upsert_batch_size
        for start in range(0, len(points), batch_size):
            batch = points[start : start + batch_size]
            with self._call("upsert"):
                self._client.upsert(
                    self.collection,
                    points=[
                        qm.PointStruct(
                            id=_point_id(point.chunk_id),
                            vector=point.vector.astype(np.float32).tolist(),
                            payload={
                                "knowledge_base_id": point.knowledge_base_id,
                                "document_id": point.document_id,
                            },
                        )
                        for point in batch
                    ],
                    wait=True,
                )

    def delete_document_except(self, document_id: str, keep_chunk_ids: Sequence[str]) -> None:
        """Delete a document's vectors other than ``keep_chunk_ids`` (its current chunks).

        Reprocessing upserts the new vectors, commits the new chunks to the database, then calls
        this: at every moment exactly one generation of the document resolves in search.
        """
        must_not: list[qm.Condition] = []
        if keep_chunk_ids:
            must_not.append(qm.HasIdCondition(has_id=[_point_id(c) for c in keep_chunk_ids]))
        with self._call("delete"):
            if not self._client.collection_exists(self.collection):
                return
            self._client.delete(
                self.collection,
                points_selector=qm.FilterSelector(
                    filter=qm.Filter(must=[_match("document_id", document_id)], must_not=must_not)
                ),
                wait=True,
            )

    def delete_document(self, document_id: str) -> None:
        self._delete(_match("document_id", document_id))

    def delete_knowledge_base(self, knowledge_base_id: str) -> None:
        self._delete(_match("knowledge_base_id", knowledge_base_id))

    def _delete(self, condition: qm.FieldCondition) -> None:
        with self._call("delete"):
            if not self._client.collection_exists(self.collection):
                return
            self._client.delete(
                self.collection,
                points_selector=qm.FilterSelector(filter=qm.Filter(must=[condition])),
                wait=True,
            )

    # --- reads --------------------------------------------------------------------------------

    def search(
        self,
        vector: Vector,
        *,
        knowledge_base_ids: Sequence[str],
        limit: int,
        document_ids: Sequence[str] | None = None,
    ) -> list[VectorHit]:
        """Nearest chunks by cosine similarity, restricted to the given knowledge bases."""
        must: list[qm.Condition] = [
            qm.FieldCondition(
                key="knowledge_base_id", match=qm.MatchAny(any=list(knowledge_base_ids))
            )
        ]
        if document_ids is not None:
            must.append(
                qm.FieldCondition(key="document_id", match=qm.MatchAny(any=list(document_ids)))
            )
        with self._call("search"):
            if not self._client.collection_exists(self.collection):
                return []
            response = self._client.query_points(
                self.collection,
                query=vector.astype(np.float32).tolist(),
                query_filter=qm.Filter(must=must),
                limit=limit,
                with_payload=True,
            )
        return [
            VectorHit(
                chunk_id=_chunk_id(point.id),
                document_id=str((point.payload or {}).get("document_id", "")),
                score=float(point.score),
            )
            for point in response.points
        ]

    def count(self, *, knowledge_base_id: str | None = None, document_id: str | None = None) -> int:
        conditions = []
        if knowledge_base_id is not None:
            conditions.append(_match("knowledge_base_id", knowledge_base_id))
        if document_id is not None:
            conditions.append(_match("document_id", document_id))
        with self._call("count"):
            if not self._client.collection_exists(self.collection):
                return 0
            result = self._client.count(
                self.collection,
                count_filter=qm.Filter(must=conditions) if conditions else None,
                exact=True,
            )
        return int(result.count)

    @contextmanager
    def _call(self, operation: str) -> Iterator[None]:
        """Serialise access and turn client failures into one clear application error."""
        with self._lock:
            try:
                yield
            except VectorStoreError:
                raise
            except Exception as exc:
                logger.warning("vector_store.error", operation=operation, error=type(exc).__name__)
                raise VectorStoreError(
                    f"The vector store failed during '{operation}': {type(exc).__name__}."
                ) from exc
