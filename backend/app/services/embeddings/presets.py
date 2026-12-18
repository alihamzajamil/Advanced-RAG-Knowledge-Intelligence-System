"""Documented input prefixes of known embedding models.

Asymmetric retrieval models are trained with instructions; leaving them out measurably hurts
retrieval. Values come from each model's card:

* BGE v1.5 (BAAI/bge-*-en-v1.5): queries get an instruction, passages none.
* E5 (intfloat/e5-*, multilingual-e5-*): "query: " and "passage: ".
"""

from __future__ import annotations

from dataclasses import dataclass

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


@dataclass(frozen=True)
class Prefixes:
    query: str
    passage: str


def default_prefixes(model_name: str) -> Prefixes:
    name = model_name.lower().rsplit("/", 1)[-1]
    if name.startswith("bge-") and name.endswith("-en-v1.5"):
        return Prefixes(query=BGE_QUERY_INSTRUCTION, passage="")
    if name.startswith(("e5-", "multilingual-e5-")):
        return Prefixes(query="query: ", passage="passage: ")
    return Prefixes(query="", passage="")


def resolve_prefixes(model_name: str, query: str | None, passage: str | None) -> Prefixes:
    """Configured prefixes, falling back to the model's documented defaults when unset."""
    defaults = default_prefixes(model_name)
    return Prefixes(
        query=defaults.query if query is None else query,
        passage=defaults.passage if passage is None else passage,
    )
