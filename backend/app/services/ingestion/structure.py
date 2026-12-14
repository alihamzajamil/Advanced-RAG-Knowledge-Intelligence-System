"""Heading detection from typography.

Used for PDFs, which rarely carry semantic structure, and for DOCX files written with direct
formatting (bold, larger text) instead of Word's heading styles. Headings are inferred from
layout:

1. The **body font size** is the size covering the most characters in the document.
2. A block is a heading candidate if it is short (at most 3 lines, 200 characters and 20 words),
   contains letters, does not end like a sentence, and either
   * is set at least 15% larger than body text, or
   * is a single bold line no smaller than body text.
3. Larger sizes get higher levels (largest = level 1). Bold body-size headings rank below every
   size-based level.

Markdown, and DOCX files that use heading styles, carry explicit markup instead.
"""

from __future__ import annotations

from collections import Counter

from app.services.ingestion.types import BlockKind, RawBlock, RawPage

SIZE_RATIO = 1.15
MAX_HEADING_CHARS = 200
MAX_HEADING_WORDS = 20
MAX_HEADING_LINES = 3
MAX_LEVEL = 6


def body_font_size(pages: list[RawPage]) -> float | None:
    """Font size that covers the most characters, or ``None`` without font information."""
    weights: Counter[float] = Counter()
    for page in pages:
        for block in page.blocks:
            if block.font_size:
                weights[block.font_size] += len(block.text)
    return weights.most_common(1)[0][0] if weights else None


def _looks_like_heading_text(block: RawBlock) -> bool:
    text = block.text.strip()
    return (
        0 < len(text) <= MAX_HEADING_CHARS
        and len(text.split()) <= MAX_HEADING_WORDS
        and block.line_count <= MAX_HEADING_LINES
        and any(ch.isalpha() for ch in text)
        and not text.endswith((".", ",", ";"))
    )


def detect_headings_from_typography(pages: list[RawPage]) -> int:
    """Mark heading blocks in place and assign levels. Returns the number of headings found."""
    body = body_font_size(pages)
    if body is None:
        return 0

    size_based: list[RawBlock] = []
    bold_based: list[RawBlock] = []
    for page in pages:
        for block in page.blocks:
            if block.kind is not BlockKind.PARAGRAPH or not block.font_size:
                continue
            if not _looks_like_heading_text(block):
                continue
            if block.font_size >= body * SIZE_RATIO:
                size_based.append(block)
            elif block.bold and block.line_count == 1 and block.font_size >= body:
                bold_based.append(block)

    sizes = sorted({block.font_size for block in size_based if block.font_size}, reverse=True)
    level_for_size = {size: min(index + 1, MAX_LEVEL) for index, size in enumerate(sizes)}
    for block in size_based:
        assert block.font_size is not None  # noqa: S101 - filtered above
        block.kind = BlockKind.HEADING
        block.level = level_for_size[block.font_size]
    bold_level = min(len(sizes) + 1, MAX_LEVEL)
    for block in bold_based:
        block.kind = BlockKind.HEADING
        block.level = bold_level
    return len(size_based) + len(bold_based)
