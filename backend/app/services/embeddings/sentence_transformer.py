"""Sentence-Transformers embedder running locally on CPU."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from app.core.logging import get_logger
from app.services.embeddings.base import EmbeddingKind, Vectors

logger = get_logger(__name__)


class SentenceTransformerEmbedder:
    """Wraps a Sentence-Transformers model loaded from a local directory.

    The model is loaded lazily on first use, so the API starts instantly and only processes that
    embed pay the load cost. ``encode`` is guarded by a lock: worker threads share one model
    instance instead of each holding a copy in memory.
    """

    def __init__(
        self,
        model_name: str,
        model_dir: Path,
        *,
        batch_size: int = 32,
        query_prefix: str = "",
        passage_prefix: str = "",
    ) -> None:
        self._model_name = model_name
        self._model_dir = model_dir
        self._batch_size = batch_size
        self._prefixes: dict[EmbeddingKind, str] = {
            "query": query_prefix,
            "passage": passage_prefix,
        }
        self._model: Any = None
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        dimension = self._load().get_sentence_embedding_dimension()
        if dimension is None:
            raise RuntimeError(f"{self._model_name} does not report an embedding dimension")
        return int(dimension)

    def embed(self, texts: Sequence[str], *, kind: EmbeddingKind) -> Vectors:
        model = self._load()
        prefix = self._prefixes[kind]
        inputs = [prefix + text for text in texts] if prefix else list(texts)
        if not inputs:
            return np.zeros((0, self.dimension), dtype=np.float32)
        with self._lock:
            vectors = model.encode(
                inputs,
                batch_size=self._batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        return np.asarray(vectors, dtype=np.float32)

    def _load(self) -> Any:  # SentenceTransformer is untyped
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    logger.info("embedding.model_loading", model=self._model_name)
                    # Local weights only, and never code shipped with a model (security review).
                    self._model = SentenceTransformer(
                        str(self._model_dir),
                        device="cpu",
                        trust_remote_code=False,
                        local_files_only=True,
                    )
        return self._model
