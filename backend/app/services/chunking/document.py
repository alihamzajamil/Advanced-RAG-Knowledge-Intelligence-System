"""A document as chunkers see it: one text with page and structure maps.

Built from the stored pages, so all offsets are document-level offsets into
``"\\n\\n".join(page.text for page in pages)``: the same coordinate system used by
``DocumentPage.char_start``. A chunk ``(start, end)`` is therefore an exact, citable slice.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.services.ingestion.types import PAGE_SEPARATOR, BlockKind, ExtractedDocument


@dataclass(frozen=True)
class PageSpan:
    start: int
    end: int
    number: int | None


@dataclass(frozen=True)
class BlockSpan:
    start: int
    end: int
    kind: BlockKind
    level: int | None
    page_index: int


@dataclass(frozen=True)
class PageInput:
    """Minimal page data needed to build a :class:`DocumentView` (an ORM row fits)."""

    page_number: int | None
    char_start: int
    text: str
    blocks: list[dict[str, Any]]


class DocumentView:
    @classmethod
    def from_extracted(cls, document: ExtractedDocument) -> DocumentView:
        return cls(
            PageInput(page.number, page.char_start, page.text, [b.to_json() for b in page.blocks])
            for page in document.pages
        )

    def __init__(self, pages: Iterable[PageInput]) -> None:
        page_list = list(pages)
        self.text = PAGE_SEPARATOR.join(page.text for page in page_list)
        self.pages: list[PageSpan] = []
        self.blocks: list[BlockSpan] = []
        for index, page in enumerate(page_list):
            if self.text[page.char_start : page.char_start + len(page.text)] != page.text:
                raise ValueError(f"page {index} offsets do not match the document text")
            self.pages.append(
                PageSpan(page.char_start, page.char_start + len(page.text), page.page_number)
            )
            for block in page.blocks:
                self.blocks.append(
                    BlockSpan(
                        start=page.char_start + int(block["start"]),
                        end=page.char_start + int(block["end"]),
                        kind=BlockKind(block["kind"]),
                        level=block.get("level"),
                        page_index=index,
                    )
                )
        self._page_starts = [page.start for page in self.pages]
        self._content_starts = [b.start for b in self.blocks if b.kind is not BlockKind.HEADING]
        self._headings = [block for block in self.blocks if block.kind is BlockKind.HEADING]
        self._heading_starts = [block.start for block in self._headings]
        self._paths = self._heading_paths()

    def _heading_paths(self) -> list[tuple[str, ...]]:
        """Section path at each heading: the chain of enclosing headings, outermost first."""
        paths: list[tuple[str, ...]] = []
        stack: list[tuple[int, str]] = []
        for heading in self._headings:
            level = heading.level or 1
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, self.text[heading.start : heading.end]))
            paths.append(tuple(title for _, title in stack))
        return paths

    def section_path(self, offset: int) -> tuple[str, ...]:
        """Headings enclosing ``offset`` (empty before the first heading)."""
        index = bisect.bisect_right(self._heading_starts, offset) - 1
        return self._paths[index] if index >= 0 else ()

    def chunk_section_path(self, start: int, end: int) -> tuple[str, ...]:
        """Section of a chunk: the path at its first non-heading content.

        A chunk opening with headings ("Report", "Summary", then text) belongs to the innermost
        of them; a chunk made only of headings uses the path at its start.
        """
        index = bisect.bisect_left(self._content_starts, start)
        if index < len(self._content_starts) and self._content_starts[index] < end:
            return self.section_path(self._content_starts[index])
        return self.section_path(start)

    def chunk_section_paths(self, start: int, end: int) -> list[tuple[str, ...]]:
        """Every section whose content lies in ``[start, end)``, in document order.

        Usually one. Several when a chunk spans sections (fixed windows, or a section too small
        to stand alone merged with a neighbour), so citations can name all of them.
        """
        paths: list[tuple[str, ...]] = []
        first = bisect.bisect_left(self._content_starts, start)
        for content_start in self._content_starts[first:]:
            if content_start >= end:
                break
            path = self.section_path(content_start)
            if path not in paths:
                paths.append(path)
        return paths or [self.section_path(start)]

    def section_index(self, offset: int) -> int:
        """Index of the section containing ``offset``; -1 before the first heading."""
        return bisect.bisect_right(self._heading_starts, offset) - 1

    def page_range(self, start: int, end: int) -> tuple[int | None, int | None]:
        """Physical page numbers of the first and last page touched by ``[start, end)``."""
        if not self.pages:
            return None, None
        first = max(bisect.bisect_right(self._page_starts, start) - 1, 0)
        last = max(bisect.bisect_right(self._page_starts, max(end - 1, start)) - 1, 0)
        return self.pages[first].number, self.pages[last].number

    def page_index_range(self, start: int, end: int) -> tuple[int, int]:
        first = max(bisect.bisect_right(self._page_starts, start) - 1, 0)
        last = max(bisect.bisect_right(self._page_starts, max(end - 1, start)) - 1, 0)
        return first, last
