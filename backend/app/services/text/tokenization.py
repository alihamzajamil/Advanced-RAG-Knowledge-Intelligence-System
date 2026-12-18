"""Tokenisers that report character spans, and a token index over a document.

Chunk sizes are measured in the units the embedding model sees. Tokenisers return the character
span of every token in the *original* string, which keeps chunks exact slices of the document
text (the basis for citation offsets).
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from tokenizers import Tokenizer as HFTokenizerImpl

Span = tuple[int, int]
_WORD = re.compile(r"\S+")


class Tokenizer(Protocol):
    name: str

    def spans(self, text: str) -> list[Span]:
        """Character span ``(start, end)`` of each token, in order."""
        ...


class WhitespaceTokenizer:
    """Whitespace-separated words. Model-independent; also used in tests."""

    name = "words"

    def spans(self, text: str) -> list[Span]:
        return [match.span() for match in _WORD.finditer(text)]


class HuggingFaceTokenizer:
    """The embedding model's own fast tokenizer (``tokenizer.json``), without special tokens."""

    def __init__(self, model_dir: Path) -> None:
        self._tokenizer = HFTokenizerImpl.from_file(str(model_dir / "tokenizer.json"))
        # Chunking needs every token of arbitrarily long documents.
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()
        self.name = f"hf:{model_dir.name}"

    def spans(self, text: str) -> list[Span]:
        encoding = self._tokenizer.encode(text, add_special_tokens=False)
        return [(start, end) for start, end in encoding.offsets if end > start]


class TokenIndex:
    """Token positions of one text, for fast token counts of arbitrary character ranges."""

    def __init__(self, text: str, tokenizer: Tokenizer) -> None:
        self.text = text
        self.tokens: Sequence[Span] = tokenizer.spans(text)
        self._starts = [start for start, _ in self.tokens]
        self._ends = [end for _, end in self.tokens]

    def __len__(self) -> int:
        return len(self.tokens)

    def count(self, start: int, end: int) -> int:
        """Number of tokens lying entirely inside ``text[start:end]``."""
        if end <= start:
            return 0
        first = bisect.bisect_left(self._starts, start)
        last = bisect.bisect_right(self._ends, end)
        return max(last - first, 0)

    def token_range(self, start: int, end: int) -> tuple[int, int]:
        """Indexes ``[first, last)`` of the tokens inside ``text[start:end]``."""
        first = bisect.bisect_left(self._starts, start)
        last = bisect.bisect_right(self._ends, end)
        return first, max(first, last)
