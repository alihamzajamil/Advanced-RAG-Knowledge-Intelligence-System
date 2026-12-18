"""Locating labelled evidence in indexed documents, and deciding which chunks cover it.

All positions are character offsets in a document's text (pages joined by "\\n\\n"), the
coordinate system chunks already use.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

_SPACE = re.compile(r"\s+")

# A chunk covers an evidence quote when it contains at least this share of it.
COVERAGE_THRESHOLD = 0.5


@dataclass(frozen=True)
class PageRange:
    start: int
    end: int
    number: int | None


@dataclass(frozen=True)
class DocumentText:
    document_id: str
    filename: str
    text: str
    pages: Sequence[PageRange]

    def pages_between(self, start: int, end: int) -> list[int]:
        return [
            p.number for p in self.pages if p.number is not None and p.start < end and start < p.end
        ]


@dataclass(frozen=True)
class Span:
    """A retrieved chunk or a located quote: a range in one document."""

    document_id: str
    start: int
    end: int

    def overlap(self, other: Span) -> int:
        if self.document_id != other.document_id:
            return 0
        return max(0, min(self.end, other.end) - max(self.start, other.start))

    @property
    def length(self) -> int:
        return self.end - self.start


def _normalised_with_map(text: str) -> tuple[str, list[int]]:
    """Lower-cased text with whitespace runs collapsed, and each character's original index."""
    out: list[str] = []
    index: list[int] = []
    previous_space = False
    for i, char in enumerate(text):
        if char.isspace():
            if previous_space:
                continue
            out.append(" ")
            previous_space = True
        else:
            out.append(char.lower())
            previous_space = False
        index.append(i)
    return "".join(out), index


def locate(document: DocumentText, quote: str) -> Span | None:
    """Where ``quote`` occurs in the document, ignoring case and whitespace differences
    (extraction re-flows lines). None if it does not occur, or occurs more than once."""
    haystack, index = _normalised_with_map(document.text)
    needle = _SPACE.sub(" ", quote.strip()).lower()
    first = haystack.find(needle)
    if first < 0 or haystack.find(needle, first + 1) >= 0:
        return None
    last = first + len(needle) - 1
    return Span(document.document_id, index[first], index[last] + 1)


def coverage(chunk: Span, evidence: Span) -> float:
    """Share of the evidence quote inside the chunk (0-1)."""
    return chunk.overlap(evidence) / evidence.length if evidence.length else 0.0


def is_relevant(chunk: Span, evidence: Iterable[Span]) -> bool:
    """A chunk is relevant when it covers enough of a quote, or (for a chunk smaller than the
    quote) when most of the chunk lies inside it."""
    for item in evidence:
        overlap = chunk.overlap(item)
        if overlap and overlap >= COVERAGE_THRESHOLD * min(item.length, chunk.length):
            return True
    return False
