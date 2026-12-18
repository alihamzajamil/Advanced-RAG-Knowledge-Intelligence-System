"""The four chunking strategies.

=============  ===============================================================================
fixed          Token windows of ``chunk_size`` with ``chunk_overlap``; ignores all structure.
               The baseline.
recursive      Splits on the largest natural boundary that makes pieces fit (paragraphs, lines,
               sentences, words, then tokens) and packs pieces up to ``chunk_size`` with
               approximate ``chunk_overlap`` (whole pieces are carried over).
semantic       Embeds every sentence (with ``semantic_buffer_size`` neighbours for context) and
               cuts where the cosine distance between consecutive sentences exceeds the
               ``semantic_breakpoint_percentile``-th percentile. Groups larger than
               ``chunk_size`` are packed sentence by sentence (over-long sentences are split
               at words first). No overlap.
structure      Follows the extracted document structure: chunks do not mix sections (headings),
               a heading stays with the text that follows it, and blocks (paragraphs, list
               items, tables) are kept whole when they fit. Oversized blocks fall back to
               recursive splitting. Exception: a section smaller than ``min_chunk_size`` is
               joined to its neighbour, because a tiny chunk embeds and retrieves poorly.
=============  ===============================================================================
"""

from __future__ import annotations

import re
from collections.abc import Callable

import numpy as np

from app.core.config import ChunkingConfig
from app.services.chunking.base import token_windows
from app.services.chunking.document import BlockSpan, DocumentView
from app.services.embeddings.base import Embedder
from app.services.ingestion.types import BlockKind
from app.services.text.sentences import sentence_spans
from app.services.text.tokenization import Span, TokenIndex

Splitter = Callable[[str, int, int], list[Span]]


# --- splitting helpers --------------------------------------------------------------------------


def _split_after(pattern: re.Pattern[str]) -> Splitter:
    """Contiguous pieces covering ``[start, end)``, each ending after a separator match."""

    def split(text: str, start: int, end: int) -> list[Span]:
        pieces: list[Span] = []
        cursor = start
        for match in pattern.finditer(text, start, end):
            if match.end() > cursor:
                pieces.append((cursor, match.end()))
                cursor = match.end()
        if cursor < end:
            pieces.append((cursor, end))
        return pieces

    return split


def _split_sentences(text: str, start: int, end: int) -> list[Span]:
    sentences = sentence_spans(text, start, end)
    if len(sentences) <= 1:
        return [(start, end)]
    cuts = [s for s, _ in sentences[1:]]
    bounds = [start, *cuts, end]
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]


SPLITTERS: list[Splitter] = [
    _split_after(re.compile(r"\n\s*\n")),  # paragraphs / blocks
    _split_after(re.compile(r"\n")),  # lines (list items, table rows)
    _split_sentences,
    _split_after(re.compile(r"\s+")),  # words
]


def recursive_split(
    text: str, tokens: TokenIndex, start: int, end: int, size: int, level: int = 0
) -> list[Span]:
    """Pieces of ``[start, end)`` each at most ``size`` tokens, cut at the coarsest boundary."""
    if tokens.count(start, end) <= size:
        return [(start, end)]
    if level >= len(SPLITTERS):
        return token_windows(tokens, start, end, size, 0)
    pieces = SPLITTERS[level](text, start, end)
    if len(pieces) <= 1:
        return recursive_split(text, tokens, start, end, size, level + 1)
    result: list[Span] = []
    for piece_start, piece_end in pieces:
        result.extend(recursive_split(text, tokens, piece_start, piece_end, size, level + 1))
    return result


def pack(pieces: list[Span], tokens: TokenIndex, size: int, overlap: int) -> list[Span]:
    """Greedily join consecutive pieces up to ``size`` tokens.

    When a chunk is emitted, trailing pieces totalling at most ``overlap`` tokens are carried
    into the next chunk, so overlap never cuts through a piece.
    """
    chunks: list[Span] = []
    current: list[Span] = []
    for piece in pieces:
        if current and tokens.count(current[0][0], piece[1]) > size:
            chunks.append((current[0][0], current[-1][1]))
            while current and (
                tokens.count(current[0][0], current[-1][1]) > overlap
                or tokens.count(current[0][0], piece[1]) > size
            ):
                current.pop(0)
        current.append(piece)
    if current:
        chunks.append((current[0][0], current[-1][1]))
    return chunks


# --- strategies ---------------------------------------------------------------------------------


class FixedSizeStrategy:
    name = "fixed"

    def __init__(self, config: ChunkingConfig) -> None:
        self._config = config

    def split(self, document: DocumentView, tokens: TokenIndex) -> list[Span]:
        return token_windows(
            tokens, 0, len(document.text), self._config.chunk_size, self._config.chunk_overlap
        )


class RecursiveStrategy:
    name = "recursive"

    def __init__(self, config: ChunkingConfig) -> None:
        self._config = config

    def split(self, document: DocumentView, tokens: TokenIndex) -> list[Span]:
        size = self._config.chunk_size
        pieces = recursive_split(document.text, tokens, 0, len(document.text), size)
        return pack(pieces, tokens, size, self._config.chunk_overlap)


class SemanticStrategy:
    name = "semantic"

    def __init__(self, config: ChunkingConfig, embedder: Embedder) -> None:
        self._config = config
        self._embedder = embedder

    def split(self, document: DocumentView, tokens: TokenIndex) -> list[Span]:
        text = document.text
        sentences = [
            span
            for block in document.blocks
            for span in sentence_spans(text, block.start, block.end)
        ]
        if len(sentences) < 2:
            return sentences
        groups = self._group(text, sentences)
        size = self._config.chunk_size
        spans: list[Span] = []
        for group in groups:
            if tokens.count(group[0][0], group[-1][1]) <= size:
                spans.append((group[0][0], group[-1][1]))
            else:
                # A sentence longer than chunk_size is itself split (at words) before packing.
                pieces = [
                    piece
                    for start, end in group
                    for piece in recursive_split(text, tokens, start, end, size)
                ]
                spans.extend(pack(pieces, tokens, size, 0))
        return spans

    def _group(self, text: str, sentences: list[Span]) -> list[list[Span]]:
        buffer = self._config.semantic_buffer_size
        windows = [
            " ".join(text[s:e] for s, e in sentences[max(0, i - buffer) : i + buffer + 1])
            for i in range(len(sentences))
        ]
        vectors = self._embedder.embed(windows, kind="passage")
        # Vectors are L2-normalised: the dot product is the cosine similarity.
        distances = 1.0 - np.sum(vectors[:-1] * vectors[1:], axis=1)
        threshold = float(np.percentile(distances, self._config.semantic_breakpoint_percentile))
        groups: list[list[Span]] = [[sentences[0]]]
        for index, distance in enumerate(distances):
            if distance > threshold:
                groups.append([])
            groups[-1].append(sentences[index + 1])
        return groups


class StructureStrategy:
    name = "structure"

    def __init__(self, config: ChunkingConfig) -> None:
        self._config = config

    def split(self, document: DocumentView, tokens: TokenIndex) -> list[Span]:
        size = self._config.chunk_size
        spans: list[Span] = []
        carry: Span | None = None  # a section too small to stand alone, joined to the next
        for section in self._sections(document.blocks):
            section_spans = self._chunk_section(document.text, tokens, section, size)
            if carry is not None and section_spans:
                joined = (carry[0], section_spans[0][1])
                if tokens.count(*joined) <= size:
                    section_spans[0] = joined
                else:
                    spans.append(carry)
                carry = None
            if (
                len(section_spans) == 1
                and tokens.count(*section_spans[0]) < self._config.min_chunk_size
            ):
                carry = section_spans[0]
                continue
            spans.extend(section_spans)
        if carry is not None:
            spans.append(carry)
        return spans

    @staticmethod
    def _sections(blocks: list[BlockSpan]) -> list[list[BlockSpan]]:
        sections: list[list[BlockSpan]] = []
        for block in blocks:
            if block.kind is BlockKind.HEADING or not sections:
                sections.append([])
            sections[-1].append(block)
        return sections

    def _units(self, section: list[BlockSpan]) -> list[Span]:
        """Blocks as packing units; a heading is fused with the block that follows it."""
        units: list[Span] = []
        pending_heading: Span | None = None
        for block in section:
            if block.kind is BlockKind.HEADING:
                pending_heading = (block.start, block.end)
                continue
            start = pending_heading[0] if pending_heading else block.start
            units.append((start, block.end))
            pending_heading = None
        if pending_heading is not None:
            units.append(pending_heading)
        return units

    def _chunk_section(
        self, text: str, tokens: TokenIndex, section: list[BlockSpan], size: int
    ) -> list[Span]:
        spans: list[Span] = []
        current: Span | None = None
        for unit in self._units(section):
            if current is not None and tokens.count(current[0], unit[1]) <= size:
                current = (current[0], unit[1])
                continue
            if current is not None:
                spans.append(current)
                current = None
            if tokens.count(*unit) <= size:
                current = unit
            else:
                pieces = recursive_split(text, tokens, unit[0], unit[1], size)
                spans.extend(pack(pieces, tokens, size, self._config.chunk_overlap))
        if current is not None:
            spans.append(current)
        return spans
