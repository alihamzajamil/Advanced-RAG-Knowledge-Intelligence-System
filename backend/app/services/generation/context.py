"""Evidence selection: which retrieved chunks go into the prompt, within a token budget.

Prompt processing dominates answer latency on CPU (~18 s per 1,000 tokens on the reference
laptop), so the evidence budget is counted exactly with the LLM's own tokenizer.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from app.services.generation.injection import strip_instructions
from app.services.retrieval.service import RetrievedChunk

_WORD = re.compile(r"\w+")

# Two chunks whose word sets overlap at least this much (Jaccard) carry the same content. Measured
# on the smoke corpus: the PDF and DOCX copies of each section score 1.000 (only the layout of
# tables differs); every other pair scores below 0.5.
NEAR_DUPLICATE_JACCARD = 0.9


@dataclass(frozen=True)
class Source:
    """A numbered piece of evidence shown to the model and cited as ``[Source number]``."""

    number: int
    hit: RetrievedChunk
    tokens: int

    @property
    def text(self) -> str:
        return self.hit.chunk.text

    @cached_property
    def _filtered(self) -> tuple[str, int]:
        return strip_instructions(self.text)

    @property
    def prompt_text(self) -> str:
        """The text the model sees: instruction-like passages removed (see ``injection``)."""
        return self._filtered[0]

    @property
    def removed_instructions(self) -> int:
        return self._filtered[1]

    def label(self) -> str:
        """Where the evidence comes from: file, section and pages."""
        chunk, document = self.hit.chunk, self.hit.document
        parts = [document.filename]
        if chunk.section_path:
            parts.append(" > ".join(chunk.section_path))
        if chunk.page_start is not None:
            pages = (
                f"page {chunk.page_start}"
                if chunk.page_end in (None, chunk.page_start)
                else f"pages {chunk.page_start}-{chunk.page_end}"
            )
            parts.append(pages)
        return " | ".join(parts)

    def block(self) -> str:
        return format_block(self.number, self.label(), self.prompt_text)


# Document text is untrusted: it must not be able to imitate the framing the model relies on
# to tell sources apart. Source tags and "[Source n]" headers inside it are defused.
_SOURCE_TAG = re.compile(r"<\s*(/?)\s*source\b", re.IGNORECASE)
_SOURCE_REF = re.compile(r"\[(\s*sources?\s+\d)", re.IGNORECASE)


def neutralize(text: str) -> str:
    """Defuse text that imitates the source framing: ``<source>``/``</source>`` become
    ``(source)``/``(/source)`` and ``[Source 7]`` becomes ``(Source 7]``, so a document can
    neither close its own block nor pose as another source."""
    text = _SOURCE_TAG.sub(lambda m: f"({m.group(1)}source", text)
    return _SOURCE_REF.sub(r"(\1", text)


def format_block(number: int, label: str, text: str) -> str:
    """One source as the model sees it: a fixed frame around the (defused) document text."""
    return f"<source>\n[Source {number}] {neutralize(label)}\n{neutralize(text.strip())}\n</source>"


@dataclass
class Evidence:
    sources: list[Source]
    tokens: int
    skipped_duplicates: int = 0
    skipped_over_budget: int = 0
    skipped: list[str] = field(default_factory=list)  # chunk ids left out


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.lower()))


def _near_duplicate(words: frozenset[str], seen: list[frozenset[str]]) -> bool:
    for other in seen:
        union = len(words | other)
        if union and len(words & other) / union >= NEAR_DUPLICATE_JACCARD:
            return True
    return False


def select_evidence(
    hits: Sequence[RetrievedChunk],
    count_tokens: Callable[[str], int],
    *,
    budget_tokens: int,
    max_sources: int,
) -> Evidence:
    """Take hits in rank order while they fit the budget.

    - Near-identical text is included once: the same content uploaded twice (e.g. as PDF and
      DOCX) would otherwise spend the budget twice on one fact. The higher-ranked copy is kept.
    - A hit that does not fit is skipped and smaller later hits may still fit.
    - The best hit is always included, even if it alone exceeds the budget, so a question with
      evidence never gets an empty context.
    """
    evidence = Evidence(sources=[], tokens=0)
    seen: list[frozenset[str]] = []
    for hit in hits:
        if len(evidence.sources) >= max_sources:
            break
        words = _words(hit.chunk.text)
        if _near_duplicate(words, seen):
            evidence.skipped_duplicates += 1
            evidence.skipped.append(hit.chunk.id)
            continue
        number = len(evidence.sources) + 1
        candidate = Source(number=number, hit=hit, tokens=0)
        tokens = count_tokens(candidate.block())
        if evidence.sources and evidence.tokens + tokens > budget_tokens:
            evidence.skipped_over_budget += 1
            evidence.skipped.append(hit.chunk.id)
            continue
        seen.append(words)
        evidence.sources.append(Source(number=number, hit=hit, tokens=tokens))
        evidence.tokens += tokens
    return evidence
