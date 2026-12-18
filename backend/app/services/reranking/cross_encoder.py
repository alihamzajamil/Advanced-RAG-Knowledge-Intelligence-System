"""Cross-encoder reranking.

A cross-encoder reads the query and a passage *together* and scores their relevance. That is far
more accurate than comparing two independent embeddings, but needs one model pass per pair. So
it only reorders a short candidate list produced by the fast retrievers.

ms-marco cross-encoders output a logit trained with a binary relevance objective. The sigmoid of
that logit is reported as a 0-1 relevance score (M5 uses it to refuse answering from weak
evidence).
"""

from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from app.core.logging import get_logger

logger = get_logger(__name__)


class Reranker(Protocol):
    @property
    def model_name(self) -> str: ...

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        """Relevance of each passage to ``query``, between 0 and 1."""
        ...


def sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp = math.exp(value)  # avoids overflow for large negative logits
    return exp / (1.0 + exp)


class CrossEncoderReranker:
    """Sentence-Transformers ``CrossEncoder`` loaded lazily from a local directory."""

    def __init__(
        self, model_name: str, model_dir: Path, *, batch_size: int = 16, max_length: int = 512
    ) -> None:
        self._model_name = model_name
        self._model_dir = model_dir
        self._batch_size = batch_size
        self._max_length = max_length
        self._model: Any = None
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        model = self._load()
        with self._lock:
            logits = model.predict(
                [(query, passage) for passage in passages],
                batch_size=self._batch_size,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
        return [sigmoid(float(logit)) for logit in logits]

    def _load(self) -> Any:  # CrossEncoder is untyped
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import CrossEncoder

                    logger.info("reranker.model_loading", model=self._model_name)
                    # Local weights only, and never code shipped with a model (security review).
                    self._model = CrossEncoder(
                        str(self._model_dir),
                        device="cpu",
                        max_length=self._max_length,
                        trust_remote_code=False,
                        local_files_only=True,
                    )
        return self._model
