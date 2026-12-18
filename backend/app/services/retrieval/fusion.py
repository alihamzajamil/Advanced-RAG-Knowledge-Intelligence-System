"""Reciprocal Rank Fusion (Cormack, Clarke & Buettcher, SIGIR 2009).

    rrf(d) = sum over rankings r containing d of  weight_r / (k + rank_r(d))

RRF uses only ranks, so it combines retrievers whose scores are on incomparable scales (cosine
similarity and BM25) without any score normalisation. ``k`` (default 60, the paper's value)
dampens the advantage of top ranks; items found by several retrievers rise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field


@dataclass
class FusedItem:
    item_id: str
    score: float
    ranks: dict[str, int] = field(default_factory=dict)  # retriever name -> 1-based rank


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[str]],
    *,
    k: int = 60,
    weights: Mapping[str, float] | None = None,
) -> list[FusedItem]:
    """Fuse best-first id lists. Ties keep the order of first appearance (deterministic)."""
    if k < 0:
        raise ValueError("k must be non-negative")
    fused: dict[str, FusedItem] = {}
    for name, ranking in rankings.items():
        weight = 1.0 if weights is None else weights.get(name, 1.0)
        seen: set[str] = set()
        for position, item_id in enumerate(ranking, start=1):
            if item_id in seen:  # a retriever's duplicate counts once, at its best rank
                continue
            seen.add(item_id)
            item = fused.setdefault(item_id, FusedItem(item_id, 0.0))
            item.score += weight / (k + position)
            item.ranks[name] = position
    order = {item_id: index for index, item_id in enumerate(fused)}
    return sorted(fused.values(), key=lambda item: (-item.score, order[item.item_id]))
