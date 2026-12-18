"""Chunk type, strategy interface and the finalisation shared by all strategies.

Strategies only decide *where to cut*: they return candidate character spans. Finalisation turns
spans into chunks the same way for every strategy, so they are comparable:

1. trim surrounding whitespace (spans stay exact slices of the document text);
2. split anything above ``max_chunk_size`` into token windows (hard limit for the embedder);
3. merge chunks below ``min_chunk_size`` into the previous chunk when the result still fits;
4. attach token count, physical page range and section path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.core.config import ChunkingConfig
from app.services.chunking.document import DocumentView
from app.services.text.tokenization import Span, TokenIndex


@dataclass(frozen=True)
class Chunk:
    index: int
    start: int  # document-level character offsets: text == document_text[start:end]
    end: int
    text: str
    token_count: int
    page_start: int | None
    page_end: int | None
    section_path: tuple[str, ...]  # primary: the section of the chunk's first content
    section_paths: tuple[tuple[str, ...], ...] = ()  # every section the chunk draws from


class ChunkingStrategy(Protocol):
    name: str

    def split(self, document: DocumentView, tokens: TokenIndex) -> list[Span]:
        """Return candidate chunk spans in document order (may overlap)."""
        ...


def trim_span(text: str, start: int, end: int) -> Span | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if end > start else None


def token_windows(tokens: TokenIndex, start: int, end: int, size: int, overlap: int) -> list[Span]:
    """Fixed windows of ``size`` tokens over ``[start, end)``, consecutive windows sharing
    ``overlap`` tokens. Window edges fall on token boundaries."""
    first, last = tokens.token_range(start, end)
    if first >= last:
        return [(start, end)] if end > start else []
    spans: list[Span] = []
    step = max(size - overlap, 1)
    index = first
    while index < last:
        stop = min(index + size, last)
        spans.append((tokens.tokens[index][0], tokens.tokens[stop - 1][1]))
        if stop == last:
            break
        index += step
    return spans


def finalize(
    spans: list[Span], document: DocumentView, tokens: TokenIndex, config: ChunkingConfig
) -> list[Chunk]:
    text = document.text
    sized: list[Span] = []
    for raw_start, raw_end in spans:
        trimmed = trim_span(text, raw_start, raw_end)
        if trimmed is None:
            continue
        if tokens.count(*trimmed) > config.max_chunk_size:
            sized.extend(token_windows(tokens, *trimmed, config.max_chunk_size, 0))
        else:
            sized.append(trimmed)

    merged: list[Span] = []
    for span in sized:
        if merged and tokens.count(*span) < config.min_chunk_size:
            previous = merged[-1]
            combined = (previous[0], max(previous[1], span[1]))
            if tokens.count(*combined) <= config.max_chunk_size:
                merged[-1] = combined
                continue
        merged.append(span)
    # A small *first* chunk can only merge forward.
    if len(merged) > 1 and tokens.count(*merged[0]) < config.min_chunk_size:
        combined = (merged[0][0], max(merged[0][1], merged[1][1]))
        if tokens.count(*combined) <= config.max_chunk_size:
            merged[:2] = [combined]

    chunks: list[Chunk] = []
    for index, (start, end) in enumerate(merged):
        page_start, page_end = document.page_range(start, end)
        chunks.append(
            Chunk(
                index=index,
                start=start,
                end=end,
                text=text[start:end],
                token_count=tokens.count(start, end),
                page_start=page_start,
                page_end=page_end,
                section_path=document.chunk_section_path(start, end),
                section_paths=tuple(document.chunk_section_paths(start, end)),
            )
        )
    return chunks
