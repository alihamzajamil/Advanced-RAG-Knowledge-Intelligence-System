"""Embedding model interface."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, Protocol

import numpy as np
import numpy.typing as npt

EmbeddingKind = Literal["query", "passage"]
Vector = npt.NDArray[np.float32]  # one embedding, shape (dimension,)
Vectors = npt.NDArray[np.float32]  # shape (n, dimension)


class Embedder(Protocol):
    """Turns texts into L2-normalised vectors (so dot product equals cosine similarity)."""

    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: Sequence[str], *, kind: EmbeddingKind) -> Vectors:
        """Embed ``texts``; returns an array of shape ``(len(texts), dimension)``."""
        ...
