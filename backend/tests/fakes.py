"""Deterministic, model-free stand-ins for ML components."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Sequence

import numpy as np
from fastapi import FastAPI

from app.core.config import Settings
from app.services.chunking.chunker import DocumentChunker
from app.services.conversations.rewrite import REWRITE_SYSTEM_PROMPT
from app.services.embeddings.base import EmbeddingKind, Vectors
from app.services.generation.prompt import NOT_FOUND, VERIFY_PROMPT
from app.services.indexing import ChunkIndexer
from app.services.llm.client import (
    ChatMessage,
    Completion,
    LLMUnavailableError,
    StreamEvent,
    TokenDelta,
)
from app.services.text.tokenization import WhitespaceTokenizer
from app.services.vectorstore.qdrant import QdrantVectorStore

_WORD = re.compile(r"[a-z0-9]+")


class HashingEmbedder:
    """Bag-of-words vectors via feature hashing, L2-normalised.

    Texts sharing words are similar and texts with disjoint vocabularies are orthogonal, which
    is enough to test similarity-driven logic (semantic chunking) deterministically.
    """

    model_name = "test-hashing"
    dimension = 256

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: Sequence[str], *, kind: EmbeddingKind) -> Vectors:
        self.calls.append(list(texts))
        vectors = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in _WORD.findall(text.lower()):
                digest = hashlib.blake2b(word.encode(), digest_size=4).digest()
                vectors[row, int.from_bytes(digest, "little") % self.dimension] += 1.0
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.where(norms == 0, 1.0, norms)


def make_test_chunker(embedder: HashingEmbedder | None = None) -> DocumentChunker:
    """Chunker whose ``tokens`` unit is whitespace words and whose embedder is hashing-based."""
    shared = embedder or HashingEmbedder()
    return DocumentChunker(WhitespaceTokenizer, lambda: shared)


def make_indexer(settings: Settings, embedder: HashingEmbedder | None = None) -> ChunkIndexer:
    """Indexer with the hashing embedder and an embedded Qdrant under ``settings.data_dir``."""
    shared = embedder or HashingEmbedder()
    store = QdrantVectorStore(
        settings.vector_store,
        model_name=settings.embedding.model_name,
        local_path=settings.qdrant_path,
    )
    return ChunkIndexer(lambda: shared, store, settings.embedding)


class OverlapReranker:
    """Relevance = share of the query's words present in the passage (deterministic, 0-1)."""

    model_name = "test-overlap"

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        self.calls.append((query, list(passages)))
        terms = set(_WORD.findall(query.lower()))
        if not terms:
            return [0.0 for _ in passages]
        return [len(terms & set(_WORD.findall(p.lower()))) / len(terms) for p in passages]


class ExtractiveLLM:
    """Deterministic stand-in for llama-server.

    Answers with the first sentence of the source sharing most words with the question, cited
    as ``[n]``; replies NOT_FOUND when no source shares a word. ``reply`` overrides the answer,
    ``fail`` makes calls raise like an unreachable server.
    """

    model_name = "test-llm"

    def __init__(self) -> None:
        self.calls: list[list[ChatMessage]] = []
        self.reply: str | None = None
        self.finish_reason = "stop"
        self.fail_tokenize = False
        self.fail_stream = False
        self.verify_reply = "SUPPORTED"
        self.rewrite_reply: str | None = None
        self.fail_verify = False

    def count_tokens(self, text: str) -> int:
        if self.fail_tokenize:
            raise LLMUnavailableError("LLM server is not reachable (test)")
        return len(text.split())

    def stream_chat(
        self, messages: Sequence[ChatMessage], *, max_tokens: int, temperature: float
    ) -> Iterator[StreamEvent]:
        self.calls.append(list(messages))
        if self.fail_stream:
            yield TokenDelta("Partial")
            raise LLMUnavailableError("LLM server disconnected (test)")
        if messages[0].content == REWRITE_SYSTEM_PROMPT:
            text = self.rewrite_reply or self._rewrite(messages[-1].content)
        elif messages[-1].content == VERIFY_PROMPT:
            if self.fail_verify:
                raise LLMUnavailableError("LLM server disconnected (test)")
            text = self.verify_reply
        elif self.reply is not None:
            text = self.reply
        else:
            text = self._extract(messages[-1].content)
        for i, word in enumerate(text.split(" ")):
            yield TokenDelta(word if i == 0 else f" {word}")
        yield Completion(
            finish_reason=self.finish_reason,
            prompt_tokens=sum(len(m.content.split()) for m in messages),
            cached_tokens=0,
            completion_tokens=len(text.split()),
            prompt_ms=1.0,
            generation_ms=1.0,
            model="test-llm.gguf",
        )

    def rewrite_calls(self) -> list[list[ChatMessage]]:
        return [call for call in self.calls if call[0].content == REWRITE_SYSTEM_PROMPT]

    def answer_calls(self) -> list[list[ChatMessage]]:
        return [call for call in self.calls if call[0].content != REWRITE_SYSTEM_PROMPT]

    @staticmethod
    def _rewrite(user: str) -> str:
        """Standalone question = the last question plus the conversation's first question."""
        conversation, _, last = user.partition("\n\nLast question: ")
        first = conversation.removeprefix("Conversation:\n").split("\n")[0].removeprefix("User: ")
        return f"{last.rstrip('?')} regarding {first.rstrip('?')}?"

    @staticmethod
    def _extract(user: str) -> str:
        sources_part, _, question = user.rpartition("\n\nQuestion: ")
        terms = set(_WORD.findall(question.lower())) - {"the", "a", "of", "is", "what", "how"}
        best: tuple[int, int, str] | None = None
        for block in re.split(r"\n\n(?=<source>\n)", sources_part.removeprefix("Sources:\n\n")):
            inner = block.removeprefix("<source>\n").removesuffix("\n</source>")
            header, _, body = inner.partition("\n")
            number = int(header[len("[Source ") : header.index("]")])
            overlap = len(terms & set(_WORD.findall(body.lower())))
            if overlap and (best is None or overlap > best[0]):
                prose = [para for para in body.split("\n\n") if "." in para] or [body]
                sentence = re.split(r"(?<=[.!?])\s", prose[0].strip())[0].rstrip(".")
                best = (overlap, number, sentence)
        if best is None:
            return NOT_FOUND
        return f"{best[2]} [Source {best[1]}]."


def create_test_app(settings: Settings) -> FastAPI:
    """The application with model-free fakes (whitespace tokens, hashing embedder, overlap
    reranker)."""
    from app.main import create_app

    embedder = HashingEmbedder()
    return create_app(
        settings,
        chunker=make_test_chunker(embedder),
        embedder=embedder,
        reranker=OverlapReranker(),
        llm=ExtractiveLLM(),
    )
