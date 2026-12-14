from __future__ import annotations

from app.services.ingestion.structure import body_font_size, detect_headings_from_typography
from app.services.ingestion.types import BlockKind, RawBlock, RawPage

BODY = "This is ordinary body text that runs for a while and ends with a full stop."


def page(*blocks: RawBlock) -> RawPage:
    return RawPage(number=1, blocks=list(blocks))


def test_body_font_size_is_weighted_by_characters() -> None:
    pages = [page(RawBlock("Big", font_size=24), RawBlock(BODY, font_size=11))]
    assert body_font_size(pages) == 11


def test_body_font_size_none_without_fonts() -> None:
    assert body_font_size([page(RawBlock("plain"))]) is None


def test_headings_get_levels_by_size() -> None:
    title = RawBlock("Annual Report", font_size=24)
    section = RawBlock("Financial Results", font_size=16)
    subsection = RawBlock("Revenue by region", font_size=11, bold=True)
    body = [RawBlock(BODY, font_size=11) for _ in range(5)]
    detected = detect_headings_from_typography([page(title, section, subsection, *body)])

    assert detected == 3
    assert (title.kind, title.level) == (BlockKind.HEADING, 1)
    assert (section.kind, section.level) == (BlockKind.HEADING, 2)
    assert (subsection.kind, subsection.level) == (BlockKind.HEADING, 3)
    assert all(block.kind is BlockKind.PARAGRAPH for block in body)


def test_large_text_that_reads_like_prose_is_not_a_heading() -> None:
    sentence = RawBlock("Large print sentence that ends with a period.", font_size=20)
    long_block = RawBlock("word " * 30, font_size=20)
    multi_line = RawBlock("Short", font_size=20, line_count=5)
    numbers = RawBlock("2024 2025", font_size=20)
    detect_headings_from_typography(
        [page(sentence, long_block, multi_line, numbers, RawBlock(BODY * 3, font_size=11))]
    )
    assert all(
        block.kind is BlockKind.PARAGRAPH for block in (sentence, long_block, multi_line, numbers)
    )


def test_bold_multiline_or_smaller_text_is_not_a_heading() -> None:
    bold_paragraph = RawBlock("Bold but spans lines", font_size=11, bold=True, line_count=2)
    small_bold = RawBlock("Footnote label", font_size=8, bold=True)
    detect_headings_from_typography(
        [page(bold_paragraph, small_bold, RawBlock(BODY * 3, font_size=11))]
    )
    assert bold_paragraph.kind is BlockKind.PARAGRAPH
    assert small_bold.kind is BlockKind.PARAGRAPH


def test_levels_are_capped_at_six() -> None:
    sizes = [40, 36, 32, 28, 24, 20, 18, 16]
    headings = [RawBlock(f"Heading {i}", font_size=size) for i, size in enumerate(sizes)]
    detect_headings_from_typography([page(*headings, RawBlock(BODY * 5, font_size=11))])
    assert [h.level for h in headings] == [1, 2, 3, 4, 5, 6, 6, 6]
