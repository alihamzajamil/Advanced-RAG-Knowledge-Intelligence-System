"""Text cleaning and normalisation.

Cleaning runs per block, before offsets are computed, so stored offsets always refer to the
cleaned text that is shown to users and embedded.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

from app.services.ingestion.structure import body_font_size
from app.services.ingestion.types import BlockKind, RawBlock, RawPage

# Invisible characters that break tokenisation and matching.
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"), None)
_SPACES = re.compile(r"[ \t\f\v]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")
# "12", "Page 3", "Page 3 of 10", "3/10", "- 4 -", "(iv)". Roman numerals are limited to i-xxxix
# (front-matter numbering) so ordinary words such as "mild" or "mix" never match.
_PAGE_NUMBER = re.compile(
    # \u2013 is an en dash: footers such as "\u2013 4 \u2013".
    "^(?:page\\s+)?[-\u2013(\\[]?\\s*(?:\\d{1,4}|(?=[ivx])x{0,3}(?:ix|iv|v?i{0,3}))\\s*[-\u2013)\\]]?"
    r"(?:\s*(?:of|/)\s*\d{1,4})?$",
    re.IGNORECASE,
)
_DIGITS = re.compile(r"\d+")
# Running headers and footers sit in the top or bottom band of the page.
MARGIN_BAND = 0.1
_MAX_MARGIN_CHARS = 150
_MAX_MARGIN_LINES = 2


def normalize_text(text: str, *, preserve_whitespace: bool = False) -> str:
    """Normalise unicode and whitespace.

    * NFKC normalisation (ligatures such as "ﬁ" become "fi", non-breaking spaces become spaces);
    * invisible characters (soft hyphens, zero-width spaces, BOMs) and control characters are
      removed;
    * unless ``preserve_whitespace`` (code), runs of spaces collapse to one, lines are trimmed
      and more than one blank line collapses to one.
    """
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if preserve_whitespace:
        text = _strip_control_chars(text, keep="\n\t")
        return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")
    text = _strip_control_chars(text.replace("\t", " "), keep="\n")
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    return _MANY_NEWLINES.sub("\n\n", "\n".join(lines)).strip()


def _strip_control_chars(text: str, *, keep: str) -> str:
    return "".join(ch for ch in text if ch in keep or unicodedata.category(ch) != "Cc")


def clean_blocks(blocks: list[RawBlock]) -> list[RawBlock]:
    """Normalise every block's text and drop blocks that end up empty."""
    cleaned: list[RawBlock] = []
    for block in blocks:
        block.text = normalize_text(block.text, preserve_whitespace=block.kind is BlockKind.CODE)
        if block.text:
            cleaned.append(block)
    return cleaned


def _margin_key(text: str) -> str:
    """Comparison key for header/footer detection: case- and page-number-insensitive."""
    return _DIGITS.sub("#", " ".join(text.lower().split()))


def _in_margin_band(block: RawBlock) -> bool:
    """Whether the block lies entirely in the top or bottom band of its page."""
    if block.top is None or block.bottom is None:
        return False
    return block.bottom <= MARGIN_BAND or block.top >= 1 - MARGIN_BAND


def _is_margin_candidate(block: RawBlock, body_size: float | None) -> bool:
    """Running headers and footers sit in a page margin, are short, and are not large text.

    The size rule keeps repeated *headings* ("Chapter 1", "Chapter 2", identical once digits
    are ignored) from being mistaken for running headers even if they sit high on the page.
    """
    small_enough = block.font_size is None or body_size is None or block.font_size <= body_size
    return (
        _in_margin_band(block)
        and small_enough
        and len(block.text) <= _MAX_MARGIN_CHARS
        and block.line_count <= _MAX_MARGIN_LINES
    )


def remove_repeated_margins(pages: list[RawPage]) -> int:
    """Remove running headers, footers and page numbers from paginated documents.

    Only short blocks lying in the top or bottom 10% of a page, set no larger than body text,
    are considered (see :func:`_is_margin_candidate`). Such a block is removed when

    * it looks like a page number ("12", "Page 3 of 10", "- iv -"), or
    * the same text (ignoring digits and case) appears in the margins of at least half of the
      pages with text, and on at least 3 pages.

    Returns the number of blocks removed.
    """
    body_size = body_font_size(pages)
    pages_with_text = [page for page in pages if page.blocks]
    threshold = max(3, math.ceil(len(pages_with_text) * 0.5))
    seen: Counter[str] = Counter()
    for page in pages_with_text:
        seen.update(
            {
                _margin_key(block.text)
                for block in page.blocks
                if _is_margin_candidate(block, body_size)
            }
        )
    repeated = {key for key, count in seen.items() if count >= threshold}

    removed = 0
    for page in pages_with_text:
        kept: list[RawBlock] = []
        for block in page.blocks:
            if _is_margin_candidate(block, body_size) and (
                _PAGE_NUMBER.match(block.text.strip()) or _margin_key(block.text) in repeated
            ):
                removed += 1
                continue
            kept.append(block)
        page.blocks = kept
    return removed
