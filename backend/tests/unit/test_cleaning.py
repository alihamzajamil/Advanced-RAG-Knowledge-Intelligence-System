from __future__ import annotations

import pytest

from app.services.ingestion.cleaning import (
    clean_blocks,
    normalize_text,
    remove_repeated_margins,
)
from app.services.ingestion.extractors.pdf import join_lines
from app.services.ingestion.types import BlockKind, RawBlock, RawPage


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("e\ufb03cient \ufb01le", "efficient file"),  # ligatures
        ("non\u00a0breaking", "non breaking"),
        ("soft\u00adhyphen zero\u200bwidth", "softhyphen zerowidth"),
        ("bell\x07 and\x1b escape", "bell and escape"),
        ("  many    spaces\tand tabs  ", "many spaces and tabs"),
        ("line one  \n   line two", "line one\nline two"),
        ("a\n\n\n\n\nb", "a\n\nb"),
        ("windows\r\nline\rends", "windows\nline\nends"),
        ("\ufeffBOM start", "BOM start"),
    ],
)
def test_normalize_text(raw: str, expected: str) -> None:
    assert normalize_text(raw) == expected


def test_normalize_preserves_code_whitespace() -> None:
    code = "def f():\n\treturn  1   \n\n\n    x = 2\x07"
    assert normalize_text(code, preserve_whitespace=True) == "def f():\n\treturn  1\n\n\n    x = 2"


def test_clean_blocks_drops_empty_blocks() -> None:
    blocks = [RawBlock(" kept "), RawBlock("\u200b \x07 "), RawBlock("  ", kind=BlockKind.CODE)]
    cleaned = clean_blocks(blocks)
    assert [b.text for b in cleaned] == ["kept"]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["inter-", "national trade"], "international trade"),
        (["COVID-", "19 cases"], "COVID- 19 cases"),
        (["state-of-the-", "Art"], "state-of-the- Art"),
        (["first line", "", "second"], "first line second"),
        (["  padded  ", "words "], "padded words"),
    ],
)
def test_join_lines_dehyphenates(lines: list[str], expected: str) -> None:
    assert join_lines(lines) == expected


def header(text: str, size: float = 8) -> RawBlock:
    return RawBlock(text, font_size=size, top=0.03, bottom=0.05)


def footer(text: str, size: float = 8) -> RawBlock:
    return RawBlock(text, font_size=size, top=0.95, bottom=0.97)


def body(text: str, top: float = 0.3, size: float = 11) -> RawBlock:
    return RawBlock(text, font_size=size, top=top, bottom=top + 0.05)


def test_removes_running_header_and_page_numbers() -> None:
    pages = [
        RawPage(
            number=n,
            blocks=[
                header("ACME Annual Report 2025"),
                body(f"Body text for page {n}, which is long enough to be body text."),
                body(f"Another paragraph number {n}.", top=0.5),
                footer(f"{n}"),
            ],
        )
        for n in range(1, 6)
    ]
    assert remove_repeated_margins(pages) == 10
    assert all([b.text[:4] for b in page.blocks] == ["Body", "Anot"] for page in pages)


def test_body_text_differing_only_in_numbers_is_kept() -> None:
    """Templated body paragraphs are not headers: they are not in a page margin."""
    pages = [RawPage(number=n, blocks=[body(f"Results for region {n}.")]) for n in range(1, 6)]
    assert remove_repeated_margins(pages) == 0


def test_header_with_changing_numbers_is_still_removed() -> None:
    pages = [
        RawPage(number=n, blocks=[header(f"Chapter 3 - page {n}"), body(f"Content {n}.")])
        for n in range(1, 5)
    ]
    remove_repeated_margins(pages)
    assert all(
        len(page.blocks) == 1 and page.blocks[0].text.startswith("Content") for page in pages
    )


def test_repeated_large_headings_in_the_margin_band_are_kept() -> None:
    pages = [
        RawPage(
            number=n,
            blocks=[
                header(f"Section {n} Results", size=16),
                body("Plenty of body text here. " * 4),
            ],
        )
        for n in range(1, 5)
    ]
    assert remove_repeated_margins(pages) == 0


def test_margin_text_on_too_few_pages_is_kept() -> None:
    pages = [RawPage(number=n, blocks=[body(f"Unique body {n}.")]) for n in range(1, 7)]
    for page in pages[:2]:
        page.blocks.insert(0, header("Draft - do not distribute"))
    assert remove_repeated_margins(pages) == 0


def test_page_number_like_words_in_margins_are_kept() -> None:
    pages = [RawPage(number=1, blocks=[header("mild"), body("Body text."), footer("mix")])]
    assert remove_repeated_margins(pages) == 0


def test_blocks_without_position_are_never_margins() -> None:
    pages = [RawPage(number=n, blocks=[RawBlock("12"), RawBlock("Same text")]) for n in range(5)]
    assert remove_repeated_margins(pages) == 0
