"""Persistent embedding cache.

Embedding is the most expensive step of ingestion on a CPU (~20-35 chunks/s). Reprocessing a
document (new chunking settings, extraction fixes) mostly produces chunk texts that were already
embedded, so vectors are cached by content:

    key = sha256(model_name, kind, prefixed input text)

The key includes everything that changes the vector, so a different model or prefix can never
return a stale vector. Vectors are stored as raw float32 bytes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.models.embedding_cache import EmbeddingCacheEntry
from app.services.embeddings.base import Embedder, EmbeddingKind, Vector, Vectors

_LOOKUP_BATCH = 500  # stays below SQLite's bound-parameter limit


def cache_key(model_name: str, kind: EmbeddingKind, text: str) -> str:
    digest = hashlib.sha256()
    for part in (model_name, kind, text):
        digest.update(part.encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0


class CachedEmbedder:
    """An :class:`Embedder` that serves repeated texts from the database.

    Only passages are cached: they are re-embedded on every reprocess, while queries are
    one-off. ``embed_with_stats`` also reports cache hits and misses (for timings and logs).
    """

    def __init__(self, inner: Embedder, session_factory: sessionmaker[Session]) -> None:
        self._inner = inner
        self._sessions = session_factory

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    @property
    def dimension(self) -> int:
        return self._inner.dimension

    def embed(self, texts: Sequence[str], *, kind: EmbeddingKind) -> Vectors:
        vectors, _ = self.embed_with_stats(texts, kind=kind)
        return vectors

    def embed_with_stats(
        self, texts: Sequence[str], *, kind: EmbeddingKind
    ) -> tuple[Vectors, CacheStats]:
        if kind == "query" or not texts:
            return self._inner.embed(texts, kind=kind), CacheStats(misses=len(texts))

        keys = [cache_key(self.model_name, kind, text) for text in texts]
        found = self._lookup(set(keys))
        missing = list(dict.fromkeys(key for key in keys if key not in found))  # input order
        if missing:
            first_text = {key: text for key, text in zip(keys, texts, strict=True)}
            computed = self._inner.embed([first_text[key] for key in missing], kind=kind)
            fresh = dict(zip(missing, computed, strict=True))
            self._store(fresh)
            found.update(fresh)
        stacked: Vectors = np.stack([found[key] for key in keys]).astype(np.float32)
        return stacked, CacheStats(hits=len(texts) - len(missing), misses=len(missing))

    def _lookup(self, keys: set[str]) -> dict[str, Vector]:
        found: dict[str, Vector] = {}
        ordered = sorted(keys)
        with self._sessions() as session:
            for start in range(0, len(ordered), _LOOKUP_BATCH):
                rows = session.execute(
                    select(EmbeddingCacheEntry.key, EmbeddingCacheEntry.vector).where(
                        EmbeddingCacheEntry.model_name == self.model_name,
                        EmbeddingCacheEntry.key.in_(ordered[start : start + _LOOKUP_BATCH]),
                    )
                )
                for key, blob in rows:
                    found[key] = np.frombuffer(blob, dtype=np.float32)
        return found

    def _store(self, vectors: dict[str, Vector]) -> None:
        rows = [
            {
                "model_name": self.model_name,
                "key": key,
                "dimension": int(vector.shape[0]),
                "vector": np.asarray(vector, dtype=np.float32).tobytes(),
            }
            for key, vector in vectors.items()
        ]
        with self._sessions() as session:
            bind = session.get_bind()
            insert = postgresql_insert if bind.dialect.name == "postgresql" else sqlite_insert
            for start in range(0, len(rows), _LOOKUP_BATCH):
                # A concurrent worker may have stored the same key: keep the first one.
                statement = insert(EmbeddingCacheEntry).values(rows[start : start + _LOOKUP_BATCH])
                session.execute(statement.on_conflict_do_nothing())
            session.commit()
