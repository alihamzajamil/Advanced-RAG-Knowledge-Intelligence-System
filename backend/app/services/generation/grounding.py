"""Citation parsing and grounding checks for generated answers.

These checks are deterministic heuristics, not proof of faithfulness: they catch citations to
sources that do not exist, sentences with no citation, and numbers that appear in none of the
cited sources (the most common and most harmful kind of hallucination in document Q&A). The
evaluation framework (M7) measures how well they agree with judged answers.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.services.generation.context import Source
from app.services.retrieval.keyword import STOPWORDS
from app.services.text.sentences import sentence_spans

# "[1]", "[1, 3]", "[Source 1]", "[Sources 1, 2]", "[Source 1; Source 3]" (case-insensitive).
_REF = r"(?:sources?\s*)?\d{1,3}"
_CITATION = re.compile(rf"\[({_REF}(?:\s*[,;]\s*{_REF})*)\]", re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[^\W\d_]{3,}")
_SUFFIXES = ("ing", "ed", "es", "s")

GroundingStatus = Literal["grounded", "partially_grounded", "ungrounded", "not_applicable"]

# A cited sentence counts as supported when this share of its content words occur in the
# sources it cites. A heuristic default, to be calibrated against judged answers in M7.
MIN_LEXICAL_SUPPORT = 0.6


@dataclass(frozen=True)
class Citation:
    number: int
    source: Source


@dataclass
class GroundingReport:
    status: GroundingStatus
    cited_sources: list[int] = field(default_factory=list)
    invalid_citations: list[int] = field(default_factory=list)
    sentences: int = 0
    uncited_sentences: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    weakly_supported_sentences: list[str] = field(default_factory=list)
    lexical_support: float | None = None


def cited_numbers(text: str) -> list[int]:
    """Citation numbers in order of appearance, e.g. "x [Source 2][1, 3]" -> [2, 1, 3]."""
    numbers: list[int] = []
    for match in _CITATION.finditer(text):
        numbers.extend(int(n) for n in re.findall(r"\d+", match.group(1)))
    return numbers


_CITATION_WITH_SPACE = re.compile(r"\s*" + _CITATION.pattern, re.IGNORECASE)


def strip_citations(text: str) -> str:
    return _CITATION_WITH_SPACE.sub("", text)


def resolve_citations(answer: str, sources: Sequence[Source]) -> tuple[list[Citation], list[int]]:
    """Valid citations (deduplicated, in first-use order) and numbers with no such source."""
    by_number = {source.number: source for source in sources}
    citations: list[Citation] = []
    invalid: list[int] = []
    for number in cited_numbers(answer):
        if number in by_number:
            if all(c.number != number for c in citations):
                citations.append(Citation(number, by_number[number]))
        elif number not in invalid:
            invalid.append(number)
    return citations, invalid


def _normalise_number(token: str) -> str:
    return token.replace(",", "")


def _stem(word: str) -> str:
    word = word.lower()
    for suffix in _SUFFIXES:
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _content_words(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text) if w.lower() not in STOPWORDS}


def check_grounding(answer: str, sources: Sequence[Source]) -> GroundingReport:
    citations, invalid = resolve_citations(answer, sources)
    by_number = {source.number: source for source in sources}
    report = GroundingReport(
        status="ungrounded",
        cited_sources=[c.number for c in citations],
        invalid_citations=invalid,
    )
    all_text = "\n".join(source.text for source in sources)
    support: list[float] = []
    for start, end in sentence_spans(answer):
        sentence = answer[start:end]
        claim = strip_citations(sentence).strip()
        words = _content_words(claim)
        if len(re.findall(r"\w+", claim)) < 3 or claim.endswith(":"):
            continue  # list headers, fragments
        report.sentences += 1
        cited = [by_number[n] for n in cited_numbers(sentence) if n in by_number]
        if not cited:
            report.uncited_sentences.append(claim)
        evidence = "\n".join(s.text for s in cited) if cited else all_text
        evidence_numbers = {_normalise_number(n) for n in _NUMBER.findall(evidence)}
        for number in _NUMBER.findall(claim):
            if (
                _normalise_number(number) not in evidence_numbers
                and number not in report.unsupported_numbers
            ):
                report.unsupported_numbers.append(number)
        if cited and words:
            share = len(words & _content_words(evidence)) / len(words)
            support.append(share)
            if share < MIN_LEXICAL_SUPPORT:
                report.weakly_supported_sentences.append(claim)
    if support:
        report.lexical_support = round(sum(support) / len(support), 3)
    if not citations:
        report.status = "ungrounded"
    elif (
        invalid
        or report.uncited_sentences
        or report.unsupported_numbers
        or report.weakly_supported_sentences
    ):
        report.status = "partially_grounded"
    else:
        report.status = "grounded"
    return report
