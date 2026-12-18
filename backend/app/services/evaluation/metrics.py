"""Deterministic retrieval and answer metrics.

Retrieval metrics are computed over *evidence units* (labelled quotes), because the right chunk
differs between chunking configurations while the quote does not:

- precision@k: share of the top k chunks that are relevant (``matching.is_relevant``);
  divided by k even when fewer chunks were returned.
- recall@k: share of the question's quotes covered (≥ 50%) by some chunk in the top k.
- hit@k: 1 if at least one quote is covered in the top k.
- MRR: 1 / rank of the first relevant chunk (0 if none in the ranking).
- nDCG@k: binary gain, each quote credited once at the first rank that covers it; the ideal
  ranking covers one new quote per rank.
- document recall@k / page recall@k: share of labelled documents / (document, page) pairs that
  appear among the top k chunks (pages only for paginated formats).
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.services.evaluation.matching import COVERAGE_THRESHOLD, Span, coverage, is_relevant


@dataclass(frozen=True)
class RankedChunk:
    span: Span
    pages: tuple[int, ...]  # physical pages the chunk spans (empty for unpaginated formats)


def retrieval_metrics(
    ranking: Sequence[RankedChunk],
    evidence: Sequence[Span],
    ks: Sequence[int],
    *,
    labelled_pages: set[tuple[str, int]],
) -> dict[str, float]:
    relevant = [is_relevant(item.span, evidence) for item in ranking]
    first_cover: list[int | None] = []
    for quote in evidence:
        rank = next(
            (
                i
                for i, item in enumerate(ranking, start=1)
                if coverage(item.span, quote) >= COVERAGE_THRESHOLD
            ),
            None,
        )
        first_cover.append(rank)
    documents = {quote.document_id for quote in evidence}

    out: dict[str, float] = {}
    first_relevant = next((i for i, rel in enumerate(relevant, start=1) if rel), None)
    out["mrr"] = 1.0 / first_relevant if first_relevant else 0.0
    for k in ks:
        top = ranking[:k]
        covered = [r is not None and r <= k for r in first_cover]
        out[f"precision@{k}"] = sum(relevant[:k]) / k
        out[f"recall@{k}"] = sum(covered) / len(evidence)
        out[f"hit@{k}"] = 1.0 if any(covered) else 0.0
        dcg = sum(1 / math.log2(r + 1) for r in first_cover if r is not None and r <= k)
        ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(evidence), k) + 1))
        out[f"ndcg@{k}"] = dcg / ideal
        found_docs = {item.span.document_id for item in top}
        out[f"document_recall@{k}"] = len(documents & found_docs) / len(documents)
        if labelled_pages:
            found_pages = {(item.span.document_id, p) for item in top for p in item.pages}
            out[f"page_recall@{k}"] = len(labelled_pages & found_pages) / len(labelled_pages)
    return out


# --- answers ------------------------------------------------------------------------------------

_SPACE = re.compile(r"\s+")


def _normalise(text: str) -> str:
    text = text.lower().replace(chr(0x2019), "'")  # typographic apostrophe
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # 1,200 -> 1200
    return _SPACE.sub(" ", text)


def fact_present(fact: str, answer: str) -> bool:
    """A key fact (``a|b`` = alternatives) occurs in the answer. Numbers must match as whole
    numbers: "8" does not match "18" or "8.5"."""
    text = _normalise(answer)
    for option in fact.split("|"):
        needle = _normalise(option.strip())
        if not needle:
            continue
        if needle[0].isdigit() or needle[-1].isdigit():
            pattern = rf"(?<![\d.]){re.escape(needle)}(?![\d]|\.\d)"
        else:
            pattern = re.escape(needle)
        if re.search(pattern, text):
            return True
    return False


def key_fact_recall(facts: Sequence[str], answer: str) -> float:
    if not facts:
        return 1.0
    return sum(fact_present(f, answer) for f in facts) / len(facts)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0
