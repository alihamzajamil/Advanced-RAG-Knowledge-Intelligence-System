"""Data types passed between the ingestion stages.

Extractors produce *raw* blocks (with format-specific signals such as font size). Cleaning and
structure detection refine them. Assembly then builds the final page text and records each
block's exact character range in it, so offsets are correct by construction:
``page.text[block.start:block.end] == block.text``.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from app.models.document import DocumentFormat

PAGE_SEPARATOR = "\n\n"
BLOCK_SEPARATOR = "\n\n"


class BlockKind(enum.StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    CODE = "code"


@dataclass
class RawBlock:
    """A block as found by an extractor, before cleaning and assembly."""

    text: str
    kind: BlockKind = BlockKind.PARAGRAPH
    level: int | None = None  # heading level, 1 = top
    # PDF layout signals used by structure detection.
    font_size: float | None = None
    bold: bool = False
    line_count: int = 1
    # Vertical extent as fractions of the page height (0 = top edge, 1 = bottom edge).
    top: float | None = None
    bottom: float | None = None


@dataclass
class RawPage:
    number: int | None  # physical page number; None for unpaginated formats
    blocks: list[RawBlock] = field(default_factory=list)
    has_images: bool = False


@dataclass
class RawDocument:
    format: DocumentFormat
    pages: list[RawPage]
    title: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    start: int
    end: int
    level: int | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind.value, "start": self.start, "end": self.end}
        if self.level is not None:
            data["level"] = self.level
        return data


@dataclass(frozen=True)
class Page:
    ordinal: int  # 0-based position in the document
    number: int | None
    text: str
    char_start: int  # offset of ``text`` within the full document text
    blocks: list[Block]


@dataclass(frozen=True)
class ExtractedDocument:
    format: DocumentFormat
    pages: list[Page]
    title: str | None
    warnings: list[str]

    @property
    def text(self) -> str:
        """The full document text; page ``char_start`` offsets index into this string."""
        return PAGE_SEPARATOR.join(page.text for page in self.pages)

    @property
    def char_count(self) -> int:
        return len(self.text)
