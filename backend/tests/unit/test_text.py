from __future__ import annotations

import pytest

from app.services.text.sentences import sentence_spans
from app.services.text.tokenization import TokenIndex, WhitespaceTokenizer


def sentences(text: str) -> list[str]:
    return [text[start:end] for start, end in sentence_spans(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("One. Two! Three? Four", ["One.", "Two!", "Three?", "Four"]),
        ("Revenue rose 18.5% in Q3. Costs fell.", ["Revenue rose 18.5% in Q3.", "Costs fell."]),
        ("Dr. Smith agreed. Then left.", ["Dr. Smith agreed.", "Then left."]),
        ("See e.g. Table 2 and i.e. Fig. 3 here.", ["See e.g. Table 2 and i.e. Fig. 3 here."]),
        ("J. R. Doe wrote it. Fine.", ["J. R. Doe wrote it.", "Fine."]),
        ('He said "Stop." Then went.', ['He said "Stop."', "Then went."]),
        ("He said “Go.” Then left.", ["He said “Go.”", "Then left."]),
        ("version 2.0 is out. ok then", ["version 2.0 is out. ok then"]),  # lowercase: no cut
        ("Item one\nItem two\n\nItem three", ["Item one", "Item two", "Item three"]),
        ("   ", []),
        ("", []),
    ],
)
def test_sentence_spans(text: str, expected: list[str]) -> None:
    assert sentences(text) == expected


def test_sentence_spans_respect_subrange_and_return_absolute_offsets() -> None:
    text = "Skip this. Keep one. Keep two. Skip too."
    start = text.index("Keep one")
    end = text.index(" Skip too")
    spans = sentence_spans(text, start, end)
    assert [text[s:e] for s, e in spans] == ["Keep one.", "Keep two."]


def test_whitespace_tokenizer_spans() -> None:
    text = "  alpha beta\n\ngamma "
    assert [text[s:e] for s, e in WhitespaceTokenizer().spans(text)] == ["alpha", "beta", "gamma"]


def test_token_index_counts_tokens_fully_inside_a_range() -> None:
    text = "aa bb cc dd"
    index = TokenIndex(text, WhitespaceTokenizer())
    assert len(index) == 4
    assert index.count(0, len(text)) == 4
    assert index.count(0, 5) == 2  # "aa bb"
    assert index.count(1, 5) == 1  # "a bb": the partial "aa" does not count
    assert index.count(3, 3) == 0
    assert index.token_range(3, 8) == (1, 3)
