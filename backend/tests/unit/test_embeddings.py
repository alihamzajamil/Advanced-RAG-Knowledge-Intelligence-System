"""Model prefixes, the embedding cache and embedding inputs."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import numpy as np
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.database.session import create_db_engine, create_session_factory
from app.services.chunking.base import Chunk
from app.services.embeddings.base import EmbeddingKind, Vectors
from app.services.embeddings.cache import CachedEmbedder, cache_key
from app.services.embeddings.presets import BGE_QUERY_INSTRUCTION, resolve_prefixes
from app.services.indexing import embedding_input
from tests.fakes import HashingEmbedder


@pytest.mark.parametrize(
    ("model", "query", "passage"),
    [
        ("BAAI/bge-small-en-v1.5", BGE_QUERY_INSTRUCTION, ""),
        ("BAAI/bge-base-en-v1.5", BGE_QUERY_INSTRUCTION, ""),
        ("intfloat/e5-small-v2", "query: ", "passage: "),
        ("intfloat/multilingual-e5-base", "query: ", "passage: "),
        ("sentence-transformers/all-MiniLM-L6-v2", "", ""),
    ],
)
def test_documented_prefixes_per_model(model: str, query: str, passage: str) -> None:
    prefixes = resolve_prefixes(model, None, None)
    assert (prefixes.query, prefixes.passage) == (query, passage)


def test_configured_prefixes_override_defaults_including_empty() -> None:
    prefixes = resolve_prefixes("BAAI/bge-small-en-v1.5", "", "doc: ")
    assert (prefixes.query, prefixes.passage) == ("", "doc: ")


def test_cache_key_depends_on_model_kind_and_text() -> None:
    base = cache_key("m", "passage", "text")
    assert base == cache_key("m", "passage", "text")
    assert (
        len(
            {
                base,
                cache_key("m2", "passage", "text"),
                cache_key("m", "query", "text"),
                cache_key("m", "passage", "text2"),
            }
        )
        == 4
    )
    # No ambiguity from concatenation: ("ab", "c") differs from ("a", "bc").
    assert cache_key("ab", "passage", "c") != cache_key("a", "passage", "bc")


class CountingEmbedder(HashingEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.embedded: list[str] = []

    def embed(self, texts: Sequence[str], *, kind: EmbeddingKind) -> Vectors:
        self.embedded.extend(texts)
        return super().embed(texts, kind=kind)


@pytest.fixture
def sessions(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = create_db_engine(settings.database_url)
    yield create_session_factory(engine)
    engine.dispose()


def test_cache_serves_repeated_passages_without_re_embedding(
    sessions: sessionmaker[Session],
) -> None:
    inner = CountingEmbedder()
    cached = CachedEmbedder(inner, sessions)
    first, stats = cached.embed_with_stats(["alpha beta", "gamma", "alpha beta"], kind="passage")
    assert (stats.hits, stats.misses) == (1, 2)  # the duplicate inside the batch is embedded once
    assert inner.embedded == ["alpha beta", "gamma"]

    second, stats = cached.embed_with_stats(["gamma", "delta", "alpha beta"], kind="passage")
    assert (stats.hits, stats.misses) == (2, 1)
    assert inner.embedded[-1] == "delta"
    np.testing.assert_array_equal(second[0], first[1])
    np.testing.assert_array_equal(second[2], first[0])
    assert second.dtype == np.float32 and second.shape == (3, HashingEmbedder.dimension)

    # Persistent: a new wrapper (e.g. after a restart) reuses the stored vectors.
    again = CachedEmbedder(CountingEmbedder(), sessions)
    _, stats = again.embed_with_stats(["alpha beta"], kind="passage")
    assert (stats.hits, stats.misses) == (1, 0)


def test_queries_are_not_cached(sessions: sessionmaker[Session]) -> None:
    inner = CountingEmbedder()
    cached = CachedEmbedder(inner, sessions)
    cached.embed(["what is alpha"], kind="query")
    _, stats = cached.embed_with_stats(["what is alpha"], kind="query")
    assert inner.embedded == ["what is alpha", "what is alpha"]
    assert (stats.hits, stats.misses) == (0, 1)


def test_cache_handles_empty_input(sessions: sessionmaker[Session]) -> None:
    vectors, stats = CachedEmbedder(CountingEmbedder(), sessions).embed_with_stats(
        [], kind="passage"
    )
    assert vectors.shape == (0, HashingEmbedder.dimension) and stats.misses == 0


def _chunk(text: str, section_path: tuple[str, ...]) -> Chunk:
    return Chunk(0, 0, len(text), text, 3, 1, 1, section_path)


@pytest.mark.parametrize(
    ("title", "path", "expected"),
    [
        ("Annual Report", ("Annual Report", "Revenue"), "Annual Report > Revenue\n\nIt rose 18%."),
        ("Handbook", ("Leave",), "Handbook > Leave\n\nIt rose 18%."),
        (None, ("Leave",), "Leave\n\nIt rose 18%."),
        (None, (), "It rose 18%."),
    ],
)
def test_embedding_input_adds_context_header(
    title: str | None, path: tuple[str, ...], expected: str
) -> None:
    assert embedding_input(_chunk("It rose 18%.", path), title, contextual=True) == expected


def test_embedding_input_without_context_is_the_chunk_text() -> None:
    chunk = _chunk("It rose 18%.", ("Revenue",))
    assert embedding_input(chunk, "Report", contextual=False) == "It rose 18%."


def test_embedding_input_header_is_bounded() -> None:
    text = embedding_input(_chunk("Body.", ("x" * 500,)), None, contextual=True)
    header = text.split("\n\n")[0]
    assert len(header) == 200


def test_embedding_input_names_every_section_of_a_merged_chunk() -> None:
    chunk = Chunk(
        0,
        0,
        5,
        "Team | 2025",
        3,
        2,
        2,
        ("Report", "Risks"),
        (("Report", "Risks"), ("Report", "Headcount")),
    )
    assert embedding_input(chunk, "Report", contextual=True).startswith(
        "Report > Risks; Headcount\n\n"
    )
