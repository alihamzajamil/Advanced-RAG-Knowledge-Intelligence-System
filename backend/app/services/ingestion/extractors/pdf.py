"""PDF extraction with PyMuPDF.

Every physical page becomes one :class:`RawPage` (empty pages included, so numbering always
matches the PDF). Text blocks keep the layout signals structure detection needs: dominant font
size, whether the block is bold, and how many lines it has.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from app.models.document import DocumentFormat
from app.services.ingestion.errors import ExtractionError
from app.services.ingestion.types import BlockKind, RawBlock, RawDocument, RawPage

_BOLD_FLAG = 16  # pymupdf.TEXT_FONT_BOLD
_BOLD_FONT_MARKERS = ("bold", "black", "heavy", "semibold")


def join_lines(lines: list[str]) -> str:
    """Join the lines of one block, repairing words hyphenated across line breaks.

    ``"inter-" + "national"`` becomes ``"international"``; a hyphen followed by an uppercase
    or non-letter character (``"COVID-" + "19"``) is kept, as it is probably a real hyphen.
    """
    result = ""
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if not result:
            result = line
        elif (
            result.endswith("-") and len(result) >= 2 and result[-2].isalpha() and line[0].islower()
        ):
            result = result[:-1] + line
        else:
            result = f"{result} {line}"
    return result


def _rows_of_lines(lines: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group a block's lines into visual rows: lines whose vertical extents overlap by more
    than half the shorter line's height sit side by side (table cells or columns)."""
    rows: list[list[dict[str, Any]]] = []
    for line in sorted(lines, key=lambda item: (item["bbox"][1], item["bbox"][0])):
        _, top, _, bottom = line["bbox"]
        if rows:
            _, row_top, _, row_bottom = rows[-1][0]["bbox"]
            overlap = min(bottom, row_bottom) - max(top, row_top)
            if overlap > 0.5 * min(bottom - top, row_bottom - row_top):
                rows[-1].append(line)
                continue
        rows.append([line])
    for row in rows:
        row.sort(key=lambda item: item["bbox"][0])
    return rows


def _line_text(line: dict[str, Any]) -> str:
    return "".join(str(span.get("text", "")) for span in line.get("spans", []))


def _span_is_bold(span: dict[str, Any]) -> bool:
    font = str(span.get("font", "")).lower()
    return bool(int(span.get("flags", 0)) & _BOLD_FLAG) or any(
        marker in font for marker in _BOLD_FONT_MARKERS
    )


def _block_from_layout(block: dict[str, Any], page_height: float) -> RawBlock | None:
    raw_lines: list[dict[str, Any]] = [
        line for line in block.get("lines", []) if _line_text(line).strip()
    ]
    if not raw_lines:
        return None
    size_weights: Counter[float] = Counter()
    bold_chars = 0
    total_chars = 0
    for line in raw_lines:
        for span in line.get("spans", []):
            visible = len(str(span.get("text", "")).strip())
            if not visible:
                continue
            total_chars += visible
            size_weights[round(float(span.get("size", 0.0)) * 2) / 2] += visible
            if _span_is_bold(span):
                bold_chars += visible

    rows = _rows_of_lines(raw_lines)
    if any(len(row) > 1 for row in rows):
        # Lines side by side: a table row (or multi-column fragment). Keep cells apart so the
        # text stays readable, and never treat it as a heading.
        kind = BlockKind.TABLE
        text = "\n".join(" | ".join(_line_text(line).strip() for line in row) for row in rows)
    else:
        kind = BlockKind.PARAGRAPH
        text = join_lines([_line_text(line) for line in raw_lines])
    if not text.strip() or not total_chars:
        return None
    _x0, y0, _x1, y1 = block.get("bbox", (0.0, 0.0, 0.0, 0.0))
    return RawBlock(
        text=text,
        kind=kind,
        font_size=size_weights.most_common(1)[0][0],
        bold=bold_chars == total_chars,
        line_count=len(rows),
        top=y0 / page_height if page_height else None,
        bottom=y1 / page_height if page_height else None,
    )


def merge_table_rows(blocks: list[RawBlock]) -> list[RawBlock]:
    """Merge consecutive table-row blocks into one table block."""
    merged: list[RawBlock] = []
    for block in blocks:
        previous = merged[-1] if merged else None
        if (
            block.kind is BlockKind.TABLE
            and previous is not None
            and previous.kind is BlockKind.TABLE
        ):
            previous.text = f"{previous.text}\n{block.text}"
            previous.line_count += block.line_count
            previous.bottom = block.bottom
            continue
        merged.append(block)
    return merged


class PdfExtractor:
    def __init__(self, *, max_pages: int) -> None:
        self._max_pages = max_pages

    def extract(self, path: Path) -> RawDocument:
        try:
            document = pymupdf.open(path)
        except Exception as exc:
            raise ExtractionError("The PDF could not be opened; it may be corrupted.") from exc

        with document:
            if document.needs_pass:
                raise ExtractionError(
                    "The PDF is password-protected. Remove the password and upload it again.",
                    code="encrypted_pdf",
                )
            if document.page_count > self._max_pages:
                raise ExtractionError(
                    f"The PDF has {document.page_count} pages; the limit is {self._max_pages}.",
                    code="too_many_pages",
                )

            pages: list[RawPage] = []
            for index in range(document.page_count):
                page = document.load_page(index)
                layout = page.get_text("dict", sort=True)
                blocks: list[RawBlock] = []
                has_images = False
                for item in layout.get("blocks", []):
                    if item.get("type") == 1:
                        has_images = True
                        continue
                    raw_block = _block_from_layout(item, float(page.rect.height))
                    if raw_block is not None:
                        blocks.append(raw_block)
                if not has_images and page.get_images(full=False):
                    has_images = True
                pages.append(
                    RawPage(
                        number=index + 1, blocks=merge_table_rows(blocks), has_images=has_images
                    )
                )

            title = (document.metadata or {}).get("title") or None
        return RawDocument(format=DocumentFormat.PDF, pages=pages, title=title)
