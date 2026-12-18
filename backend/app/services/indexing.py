"""Embedding of chunks for the vector index."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.core.config import EmbeddingSettings
from app.services.chunking.base import Chunk
from app.services.embeddings.base import Embedder, Vectors
from app.services.embeddings.cache import CachedEmbedder, CacheStats
from app.services.vectorstore.qdrant import QdrantVectorStore

_MAX_HEADER_CHARS = 200  # keeps the header to a few tokens of the model's 512-token window

# Version of the embedding-input format below. Documents indexed with another version are
# stale (their vectors were computed from differently built text) until reprocessed.
INDEX_VERSION = 2


def embedding_input(chunk: Chunk, title: str | None, *, contextual: bool) -> str:
    """The text whose vector represents ``chunk``.

    With ``contextual``, a short header (document title, then the section path) is prepended:
    a chunk such as "It rose 18% year over year." is ambiguous on its own. When the chunk also
    draws from other sections (a small section merged into its neighbour), their headings are
    appended: "Report > Risks; Headcount".
    """
    if not contextual:
        return chunk.text
    parts = [part for part in (title, *chunk.section_path) if part]
    # Drop a leading section equal to the title (common: the H1 is the title).
    if len(parts) > 1 and parts[0] == parts[1]:
        parts = parts[1:]
    extras = [
        path[-1]
        for path in chunk.section_paths
        if path and tuple(path) != tuple(chunk.section_path) and path[-1] not in parts
    ]
    header = " > ".join(parts) + "".join(f"; {extra}" for extra in extras)
    header = header[:_MAX_HEADER_CHARS]
    return f"{header}\n\n{chunk.text}" if header else chunk.text


@dataclass(frozen=True)
class EmbeddedChunks:
    vectors: Vectors
    cache_hits: int
    cache_misses: int
    elapsed_ms: int


class ChunkIndexer:
    """Embeds chunks with the configured model (through the cache) and owns the vector store.

    The embedder is created on first use, so the application starts without model files.
    """

    def __init__(
        self,
        embedder: Callable[[], Embedder],
        store: QdrantVectorStore,
        settings: EmbeddingSettings,
    ) -> None:
        self._embedder_factory = embedder
        self._embedder: Embedder | None = None
        self._lock = threading.Lock()
        self.store = store
        self._settings = settings

    @property
    def model_name(self) -> str:
        return self._settings.model_name

    @property
    def embedder(self) -> Embedder:
        with self._lock:
            if self._embedder is None:
                self._embedder = self._embedder_factory()
            return self._embedder

    def embed_chunks(self, chunks: Sequence[Chunk], title: str | None) -> EmbeddedChunks:
        started = time.perf_counter()
        texts = [
            embedding_input(chunk, title, contextual=self._settings.contextual_headers)
            for chunk in chunks
        ]
        embedder = self.embedder
        if isinstance(embedder, CachedEmbedder):
            vectors, stats = embedder.embed_with_stats(texts, kind="passage")
        else:
            vectors, stats = embedder.embed(texts, kind="passage"), CacheStats(misses=len(texts))
        return EmbeddedChunks(
            vectors=vectors,
            cache_hits=stats.hits,
            cache_misses=stats.misses,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
