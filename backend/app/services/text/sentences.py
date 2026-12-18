"""Rule-based sentence splitting with character spans.

A boundary is placed after ``.``, ``!`` or ``?`` (optionally followed by closing quotes or
brackets) when whitespace follows and the next word starts with an uppercase letter, digit or
opening quote. Common abbreviations, initials and decimals do not end sentences. Line breaks that
separate lines inside a block also count as boundaries (lists, table rows, short lines).

Deterministic and dependency-free; accurate enough for chunk boundaries and statistics. It is not
a linguistic parser (e.g. "U.S. Army" can still be split).
"""

from __future__ import annotations

import re

from app.services.text.tokenization import Span

_ABBREVIATIONS = frozenset(
    [
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "sr",
        "jr",
        "st",
        "vs",
        "etc",
        "e.g",
        "i.e",
        "cf",
        "fig",
        "figs",
        "no",
        "nos",
        "vol",
        "eq",
        "eqs",
        "al",
        "approx",
        "dept",
        "est",
        "inc",
        "ltd",
        "co",
        "corp",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
        "p",
        "pp",
        "ch",
        "sec",
        "ref",
        "refs",
    ]
)
_BOUNDARY = re.compile("[.!?]+[\"'\u201d\u2019)\\]]*(?=\\s+[\"'\u201c\u2018(\\[]?[A-Z0-9])")
_LINE_BREAK = re.compile(r"\n+")


def _is_abbreviation(text: str, punct_index: int) -> bool:
    if text[punct_index] != ".":
        return False
    word_start = punct_index
    while word_start > 0 and not text[word_start - 1].isspace():
        word_start -= 1
    word = text[word_start:punct_index].lower().lstrip("([\"'")
    # Single letters are initials ("J. Smith"); dotted forms like "e.g" and listed words.
    return len(word) == 1 or word in _ABBREVIATIONS


def _trimmed(text: str, start: int, end: int) -> Span | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if end > start else None


def sentence_spans(text: str, start: int = 0, end: int | None = None) -> list[Span]:
    """Spans of the sentences in ``text[start:end]``, as offsets into ``text``."""
    end = len(text) if end is None else end
    spans: list[Span] = []
    line_start = start
    for line_break in [*_LINE_BREAK.finditer(text, start, end), None]:
        line_end = line_break.start() if line_break else end
        sentence_start = line_start
        for match in _BOUNDARY.finditer(text, line_start, line_end):
            if _is_abbreviation(text, match.start()):
                continue
            span = _trimmed(text, sentence_start, match.end())
            if span:
                spans.append(span)
            sentence_start = match.end()
        span = _trimmed(text, sentence_start, line_end)
        if span:
            spans.append(span)
        if line_break is None:
            break
        line_start = line_break.end()
    return spans
