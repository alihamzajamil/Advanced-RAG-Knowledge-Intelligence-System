"""Chunking strategies, shared finalisation and comparison statistics.

Sizes use whitespace words (the test chunker's ``tokens``) so expectations are exact.
"""

from __future__ import annotations

import itertools
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import ChunkingConfig
from app.services.chunking.base import Chunk, finalize
from app.services.chunking.comparison import chunking_stats
from app.services.chunking.document import DocumentView, PageInput
from app.services.text.tokenization import TokenIndex, WhitespaceTokenizer
from tests.chunking import h, p, view, words
from tests.fakes import HashingEmbedder, make_test_chunker

STRATEGIES = ["fixed", "recursive", "semantic", "structure"]


def config(**overrides: Any) -> ChunkingConfig:
    values: dict[str, Any] = {
        "chunk_size": 20,
        "chunk_overlap": 0,
        "min_chunk_size": 1,
        "max_chunk_size": 200,
        "semantic_buffer_size": 0,
    }
    return ChunkingConfig(**(values | overrides))


def chunk(document: DocumentView, **overrides: Any) -> list[Chunk]:
    return make_test_chunker().chunk(document, config(**overrides)).chunks


def texts(chunks: list[Chunk]) -> list[str]:
    return [c.text for c in chunks]


MIXED = view(
    [
        h(1, "Guide"),
        p(words(30, "intro") + " " + words(12, "more")),
        h(2, "Setup"),
        p(words(12, "setup")),
        ("list_item", None, "- Install the tool"),
        ("table", None, "Name | Value\nport | 8080"),
        h(2, "Usage"),
        p(" ".join(words(9, f"use{i}") for i in range(6))),
    ],
    [p(words(25, "page")), ("code", None, "run --fast\nrun --slow")],
)


# --- invariants every strategy must hold --------------------------------------------------------


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize("overlap", [0, 6])
def test_chunks_are_exact_ordered_bounded_and_cover_all_text(strategy: str, overlap: int) -> None:
    cfg = config(strategy=strategy, chunk_overlap=overlap)
    chunks = make_test_chunker().chunk(MIXED, cfg).chunks
    assert chunks
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert [c.start for c in chunks] == sorted(c.start for c in chunks)
    covered = [False] * len(MIXED.text)
    for c in chunks:
        assert c.text == MIXED.text[c.start : c.end]
        assert c.text == c.text.strip() and c.text
        assert c.token_count == len(c.text.split())
        assert c.token_count <= cfg.chunk_size  # min_chunk_size=1: no merging above target
        covered[c.start : c.end] = [True] * (c.end - c.start)
    lost = [ch for ch, hit in zip(MIXED.text, covered, strict=True) if not hit and not ch.isspace()]
    assert lost == []


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_chunking_is_deterministic(strategy: str) -> None:
    assert chunk(MIXED, strategy=strategy) == chunk(MIXED, strategy=strategy)


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_empty_document_has_no_chunks(strategy: str) -> None:
    assert chunk(view([]), strategy=strategy) == []


def test_chunks_carry_physical_pages_and_none_when_unpaginated() -> None:
    paged = chunk(view([p(words(5, "a"))], [p(words(5, "b"))]), strategy="fixed", chunk_size=16)
    assert [(c.page_start, c.page_end) for c in paged] == [(1, 2)]
    flat = chunk(view([p(words(5, "a"))], numbered=False), strategy="fixed")
    assert [(c.page_start, c.page_end) for c in flat] == [(None, None)]


# --- fixed --------------------------------------------------------------------------------------


def test_fixed_windows_have_exact_size_and_overlap() -> None:
    chunks = chunk(view([p(words(50))]), strategy="fixed", chunk_overlap=5)
    sizes = [c.token_count for c in chunks]
    assert sizes == [20, 20, 20]  # windows start at words 0, 15, 30
    for previous, current in itertools.pairwise(chunks):
        assert previous.text.split()[-5:] == current.text.split()[:5]


# --- recursive ----------------------------------------------------------------------------------


def test_recursive_packs_whole_paragraphs() -> None:
    a, b, c = words(8, "a"), words(8, "b"), words(8, "c")
    assert texts(chunk(view([p(a), p(b), p(c)]), strategy="recursive")) == [f"{a}\n\n{b}", c]


def test_recursive_overlap_carries_whole_pieces() -> None:
    a, b, c = words(8, "a"), words(8, "b"), words(8, "c")
    chunks = chunk(view([p(a), p(b), p(c)]), strategy="recursive", chunk_overlap=8)
    assert texts(chunks) == [f"{a}\n\n{b}", f"{b}\n\n{c}"]


def test_recursive_splits_long_paragraph_at_sentences() -> None:
    s1, s2, s3 = words(10, "a"), words(10, "b"), words(10, "c")
    chunks = chunk(view([p(f"{s1} {s2} {s3}")]), strategy="recursive", chunk_size=16)
    assert texts(chunks) == [s1, s2, s3]


def test_recursive_falls_back_to_words_without_sentence_breaks() -> None:
    text = " ".join(f"w{i}" for i in range(45))
    chunks = chunk(view([p(text)]), strategy="recursive")
    assert [c.token_count for c in chunks] == [20, 20, 5]


# --- structure ----------------------------------------------------------------------------------


def test_structure_never_mixes_sections_and_keeps_headings_with_text() -> None:
    document = view(
        [
            h(1, "Guide"),
            p(words(8, "g")),
            h(2, "Setup"),
            p(words(8, "s")),
            h(2, "Usage"),
            p(words(8, "u")),
        ]
    )
    chunks = chunk(document, strategy="structure", chunk_size=50)
    assert [c.text.split("\n\n")[0] for c in chunks] == ["Guide", "Setup", "Usage"]
    assert [c.section_path for c in chunks] == [
        ("Guide",),
        ("Guide", "Setup"),
        ("Guide", "Usage"),
    ]


def test_structure_joins_too_small_section_to_the_next() -> None:
    document = view([h(1, "Title"), h(2, "Intro"), p(words(8))])
    chunks = chunk(document, strategy="structure", chunk_size=50, min_chunk_size=4)
    assert texts(chunks) == [f"Title\n\nIntro\n\n{words(8)}"]
    # The section is the one the chunk's content belongs to, not just its first heading.
    assert chunks[0].section_path == ("Title", "Intro")


def test_structure_keeps_small_table_whole() -> None:
    table = "Name | Value\nport | 8080\nhost | local"
    document = view([h(1, "Data"), ("table", None, table), p(words(12))])
    chunks = chunk(document, strategy="structure", chunk_size=16)
    assert texts(chunks) == [f"Data\n\n{table}", words(12)]


def test_structure_splits_oversized_block_keeping_heading_with_first_part() -> None:
    s1, s2, s3 = words(10, "a"), words(10, "b"), words(10, "c")
    chunks = chunk(view([h(1, "Title"), p(f"{s1} {s2} {s3}")]), strategy="structure", chunk_size=16)
    assert texts(chunks) == [f"Title\n\n{s1}", s2, s3]
    assert all(c.section_path == ("Title",) for c in chunks)


# --- semantic -----------------------------------------------------------------------------------

CATS = ["Cats purr when cats rest.", "Cats chase mice and cats nap.", "Cats groom cats daily."]
ROCKETS = ["Rockets burn fuel in rockets.", "Rockets reach orbit as rockets climb."]


def test_semantic_cuts_where_the_topic_changes() -> None:
    embedder = HashingEmbedder()
    document = view([p(" ".join(CATS)), p(" ".join(ROCKETS))])
    result = make_test_chunker(embedder).chunk(
        document, config(strategy="semantic", chunk_size=100)
    )
    assert texts(result.chunks) == [" ".join(CATS), " ".join(ROCKETS)]
    assert embedder.calls == [CATS + ROCKETS]  # one batch, one entry per sentence (buffer 0)


def test_semantic_buffer_embeds_neighbouring_sentences() -> None:
    embedder = HashingEmbedder()
    document = view([p(" ".join(CATS))])
    make_test_chunker(embedder).chunk(document, config(strategy="semantic", semantic_buffer_size=1))
    assert embedder.calls[0][0] == " ".join(CATS[:2])
    assert embedder.calls[0][1] == " ".join(CATS)


def test_semantic_packs_groups_larger_than_chunk_size() -> None:
    sentences = [words(10, "cats") for _ in range(4)]
    document = view([p(" ".join(sentences))])
    chunks = chunk(document, strategy="semantic", chunk_size=25)
    assert all(c.token_count <= 25 for c in chunks)
    assert all(c.text.endswith(".") for c in chunks)


def test_semantic_single_sentence_needs_no_embedding() -> None:
    embedder = HashingEmbedder()
    result = make_test_chunker(embedder).chunk(view([p("Only one.")]), config(strategy="semantic"))
    assert texts(result.chunks) == ["Only one."]
    assert embedder.calls == []


# --- finalisation -------------------------------------------------------------------------------


def _finalize(text: str, spans: list[tuple[int, int]], **overrides: Any) -> list[str]:
    document = DocumentView([PageInput(1, 0, text, [])])
    tokens = TokenIndex(text, WhitespaceTokenizer())
    return texts(finalize(spans, document, tokens, config(**overrides)))


def test_finalize_merges_small_chunks_into_previous_and_first_forward() -> None:
    text = "a b c d e f g h i j"
    spans = [(0, 1), (2, 13), (14, 15), (16, 19)]  # "a" | "b c d e f g" | "h" | "i j"
    assert _finalize(text, spans, min_chunk_size=2) == ["a b c d e f g h", "i j"]


def test_finalize_enforces_hard_maximum_and_drops_blank_spans() -> None:
    text = " ".join(f"w{i}" for i in range(50)) + "   "
    pieces = _finalize(text, [(0, len(text)), (len(text) - 3, len(text))], max_chunk_size=20)
    assert [len(piece.split()) for piece in pieces] == [20, 20, 10]


# --- configuration ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"chunk_size": 20, "chunk_overlap": 20},
        {"chunk_size": 20, "min_chunk_size": 21},
        {"chunk_size": 50, "max_chunk_size": 40},
        {"strategy": "magic"},
        {"size_unit": "chars"},
        {"unknown": 1},
    ],
)
def test_invalid_chunking_config_is_rejected(values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ChunkingConfig(**values)


# --- statistics ---------------------------------------------------------------------------------


def stats(document: DocumentView, **overrides: Any) -> Any:
    chunker = make_test_chunker()
    cfg = config(**overrides)
    return chunking_stats(chunker.chunk(document, cfg), document, WhitespaceTokenizer())


def test_stats_measure_overlap_cost_and_mid_sentence_cuts() -> None:
    result = stats(view([p(words(50))]), strategy="fixed", chunk_overlap=5)
    assert result.chunk_count == 3
    assert result.redundancy == pytest.approx(0.2)  # 60 chunk tokens for 50 distinct tokens
    assert result.coverage == 1.0
    assert result.sentence_boundary_rate == 0.0
    assert (result.tokens.min, result.tokens.max, result.tokens.mean) == (20, 20, 20.0)


def test_stats_reward_structure_alignment() -> None:
    document = view(
        [
            h(1, "Guide"),
            p(words(8, "g")),
            h(2, "Setup"),
            p(words(8, "s")),
            h(2, "Usage"),
            p(words(8, "u")),
        ]
    )
    aligned = stats(document, strategy="structure", chunk_size=50)
    assert aligned.multi_section_count == 0
    assert aligned.block_boundary_rate == 1.0
    assert aligned.sentence_boundary_rate == 1.0
    assert aligned.redundancy == 0.0
    blind = stats(document, strategy="fixed", chunk_size=16)
    assert blind.multi_section_count > 0


def test_stats_count_page_spanning_and_undersized_chunks() -> None:
    document = view([p("Tiny.")], [p("Text.")])
    result = stats(document, strategy="fixed", min_chunk_size=10, chunk_size=20)
    assert result.multi_page_count == 1
    assert result.below_min_count == 1
    assert result.above_max_count == 0


# --- document view ------------------------------------------------------------------------------


def test_document_view_maps_offsets_to_pages_and_sections() -> None:
    document = view([p("Preface."), h(1, "Intro"), p("Body.")], [h(2, "Detail"), p("More.")])
    assert document.section_path(0) == ()  # before the first heading
    assert document.section_path(document.text.index("Body")) == ("Intro",)
    assert document.section_path(document.text.index("More")) == ("Intro", "Detail")
    more = document.text.index("More")
    assert document.page_range(0, more + 5) == (1, 2)
    assert document.page_range(more, more + 5) == (2, 2)


def test_document_view_rejects_inconsistent_page_offsets() -> None:
    with pytest.raises(ValueError, match="offsets"):
        DocumentView([PageInput(1, 0, "one", []), PageInput(2, 3, "two", [])])


def test_model_directory_must_exist(tmp_path: Any) -> None:
    from app.services.models import ModelNotAvailableError, local_model_dir

    (tmp_path / "BAAI--bge-small-en-v1.5").mkdir()
    assert local_model_dir("BAAI/bge-small-en-v1.5", tmp_path).name == "BAAI--bge-small-en-v1.5"
    with pytest.raises(ModelNotAvailableError, match="download_models"):
        local_model_dir("org/missing", tmp_path)


def test_chunk_spanning_sections_lists_every_section() -> None:
    """A merged small section must stay citable under its own heading."""
    table = "Team | 2025\nEngineering | 290"
    document = view(
        [
            h(1, "Report"),
            h(2, "Risks"),
            p(words(40, "risk")),
            h(2, "Headcount"),
            ("table", None, table),
        ]
    )
    chunks = chunk(document, strategy="structure", chunk_size=60, min_chunk_size=10)
    assert len(chunks) == 1  # the tiny Headcount section is joined to Risks
    assert chunks[0].section_path == ("Report", "Risks")
    assert chunks[0].section_paths == (("Report", "Risks"), ("Report", "Headcount"))


def test_chunk_within_one_section_has_a_single_section_path() -> None:
    document = view([h(1, "Guide"), p(words(10)), h(2, "Setup"), p(words(10, "s"))])
    for c in chunk(document, strategy="structure", chunk_size=50):
        assert c.section_paths == (c.section_path,)


def test_chunk_without_content_blocks_uses_section_at_start() -> None:
    document = view([h(1, "Only heading")])
    (only,) = chunk(document, strategy="structure")
    assert only.section_paths == (("Only heading",),)
