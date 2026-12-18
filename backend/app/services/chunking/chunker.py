"""Entry point: chunk a document with a given configuration."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.core.config import ChunkingConfig
from app.services.chunking.base import Chunk, ChunkingStrategy, finalize
from app.services.chunking.document import DocumentView
from app.services.chunking.strategies import (
    FixedSizeStrategy,
    RecursiveStrategy,
    SemanticStrategy,
    StructureStrategy,
)
from app.services.embeddings.base import Embedder
from app.services.text.tokenization import TokenIndex, Tokenizer, WhitespaceTokenizer


@dataclass(frozen=True)
class ChunkingResult:
    chunks: list[Chunk]
    config: ChunkingConfig
    tokenizer: str
    total_tokens: int
    elapsed_ms: float


class DocumentChunker:
    """Builds strategies on demand; model-backed pieces are created lazily and shared.

    Args:
        model_tokenizer: factory for the embedding model's tokenizer (``size_unit="tokens"``).
        embedder: factory for the embedder used by semantic chunking.
    """

    def __init__(
        self,
        model_tokenizer: Callable[[], Tokenizer],
        embedder: Callable[[], Embedder],
    ) -> None:
        self._model_tokenizer_factory = model_tokenizer
        self._embedder_factory = embedder
        self._model_tokenizer: Tokenizer | None = None
        self._lock = threading.Lock()

    def tokenizer(self, config: ChunkingConfig) -> Tokenizer:
        if config.size_unit == "words":
            return WhitespaceTokenizer()
        with self._lock:
            if self._model_tokenizer is None:
                self._model_tokenizer = self._model_tokenizer_factory()
            return self._model_tokenizer

    def strategy(self, config: ChunkingConfig) -> ChunkingStrategy:
        if config.strategy == "fixed":
            return FixedSizeStrategy(config)
        if config.strategy == "recursive":
            return RecursiveStrategy(config)
        if config.strategy == "semantic":
            return SemanticStrategy(config, self._embedder_factory())
        return StructureStrategy(config)

    def chunk(self, document: DocumentView, config: ChunkingConfig) -> ChunkingResult:
        started = time.perf_counter()
        tokenizer = self.tokenizer(config)
        tokens = TokenIndex(document.text, tokenizer)
        spans = self.strategy(config).split(document, tokens)
        chunks = finalize(spans, document, tokens, config)
        return ChunkingResult(
            chunks=chunks,
            config=config,
            tokenizer=tokenizer.name,
            total_tokens=len(tokens),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
        )
