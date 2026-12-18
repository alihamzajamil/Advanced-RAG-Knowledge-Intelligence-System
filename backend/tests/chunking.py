"""Helpers to build chunking inputs without running extraction."""

from __future__ import annotations

from app.services.chunking.document import DocumentView, PageInput
from app.services.ingestion.types import PAGE_SEPARATOR

# (kind, level, text)
BlockSpec = tuple[str, int | None, str]


def view(*pages: list[BlockSpec], numbered: bool = True) -> DocumentView:
    """A document from pages of blocks, laid out exactly as the ingestion pipeline does."""
    inputs: list[PageInput] = []
    offset = 0
    for number, blocks in enumerate(pages, start=1):
        text_parts: list[str] = []
        block_json: list[dict[str, object]] = []
        cursor = 0
        for kind, level, text in blocks:
            if text_parts:
                cursor += len(PAGE_SEPARATOR)
            block_json.append(
                {"kind": kind, "level": level, "start": cursor, "end": cursor + len(text)}
            )
            text_parts.append(text)
            cursor += len(text)
        page_text = PAGE_SEPARATOR.join(text_parts)
        inputs.append(PageInput(number if numbered else None, offset, page_text, block_json))
        offset += len(page_text) + len(PAGE_SEPARATOR)
    return DocumentView(inputs)


def words(count: int, word: str = "word") -> str:
    """One sentence of exactly ``count`` whitespace-separated words, capitalised, ending in '.'."""
    return " ".join([word.capitalize() + "0", *(f"{word}{i}" for i in range(1, count))]) + "."


def h(level: int, text: str) -> BlockSpec:
    return ("heading", level, text)


def p(text: str) -> BlockSpec:
    return ("paragraph", None, text)
