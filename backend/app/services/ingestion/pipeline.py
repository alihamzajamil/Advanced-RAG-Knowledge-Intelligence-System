"""Extraction pipeline: stored file -> cleaned, structured pages with exact offsets.

Stages: extract (format-specific) -> remove running headers/footers (PDF) -> detect headings
(PDF) -> clean and normalise -> quality checks -> assemble pages and offsets.
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import IngestionSettings
from app.core.logging import get_logger
from app.models.document import DocumentFormat
from app.services.ingestion.cleaning import clean_blocks, normalize_text, remove_repeated_margins
from app.services.ingestion.errors import ExtractionError
from app.services.ingestion.extractors import get_extractor
from app.services.ingestion.structure import detect_headings_from_typography
from app.services.ingestion.types import (
    BLOCK_SEPARATOR,
    PAGE_SEPARATOR,
    Block,
    BlockKind,
    ExtractedDocument,
    Page,
    RawDocument,
)

logger = get_logger(__name__)

_MAX_TITLE_CHARS = 500
_MAX_LISTED_PAGES = 10


def assemble(raw: RawDocument) -> list[Page]:
    """Join blocks into page texts, recording each block's character range.

    Offsets are computed while building the strings, so for every block
    ``page.text[block.start:block.end] == block.text`` and every page satisfies
    ``document.text[page.char_start:page.char_start + len(page.text)] == page.text``.
    """
    pages: list[Page] = []
    doc_offset = 0
    for ordinal, raw_page in enumerate(raw.pages):
        parts: list[str] = []
        blocks: list[Block] = []
        cursor = 0
        for raw_block in raw_page.blocks:
            if parts:
                cursor += len(BLOCK_SEPARATOR)
            start = cursor
            cursor += len(raw_block.text)
            parts.append(raw_block.text)
            blocks.append(
                Block(
                    kind=raw_block.kind,
                    text=raw_block.text,
                    start=start,
                    end=cursor,
                    level=raw_block.level if raw_block.kind is BlockKind.HEADING else None,
                )
            )
        text = BLOCK_SEPARATOR.join(parts)
        pages.append(
            Page(
                ordinal=ordinal,
                number=raw_page.number,
                text=text,
                char_start=doc_offset,
                blocks=blocks,
            )
        )
        doc_offset += len(text) + len(PAGE_SEPARATOR)
    return pages


def _has_headings(raw: RawDocument) -> bool:
    return any(block.kind is BlockKind.HEADING for page in raw.pages for block in page.blocks)


def _format_pages(numbers: list[int]) -> str:
    shown = ", ".join(str(n) for n in numbers[:_MAX_LISTED_PAGES])
    return shown + (f" and {len(numbers) - _MAX_LISTED_PAGES} more" if len(numbers) > 10 else "")


class ExtractionPipeline:
    """Turns a stored upload into an :class:`ExtractedDocument`."""

    def __init__(self, settings: IngestionSettings) -> None:
        self._settings = settings

    def run(self, path: Path, doc_format: DocumentFormat) -> ExtractedDocument:
        raw = get_extractor(doc_format, self._settings).extract(path)

        removed_margins = 0
        headings_found = 0
        if doc_format is DocumentFormat.PDF:
            removed_margins = remove_repeated_margins(raw.pages)
            headings_found = detect_headings_from_typography(raw.pages)
        elif doc_format is DocumentFormat.DOCX and not _has_headings(raw):
            # Hand-formatted Word document: no heading styles, so infer from bold/size.
            headings_found = detect_headings_from_typography(raw.pages)
        for page in raw.pages:
            page.blocks = clean_blocks(page.blocks)

        self._check_quality(raw)
        pages = assemble(raw)
        title = self._title(raw)
        logger.info(
            "ingestion.extracted",
            format=doc_format.value,
            pages=len(pages),
            blocks=sum(len(page.blocks) for page in pages),
            headings_detected=headings_found,
            margin_blocks_removed=removed_margins,
        )
        return ExtractedDocument(
            format=doc_format, pages=pages, title=title, warnings=list(raw.warnings)
        )

    def _check_quality(self, raw: RawDocument) -> None:
        total_chars = sum(len(b.text) for page in raw.pages for b in page.blocks)
        if raw.format is DocumentFormat.PDF:
            image_only = [
                page.number
                for page in raw.pages
                if page.has_images and not page.blocks and page.number is not None
            ]
            if total_chars < self._settings.min_chars_per_page * max(len(raw.pages), 1):
                raise ExtractionError(
                    "No extractable text was found. The PDF appears to contain scanned images; "
                    "OCR is not supported.",
                    code="no_text",
                )
            if image_only:
                raw.warnings.append(
                    f"{len(image_only)} page(s) contain images but no extractable text and were "
                    f"not indexed (OCR is not supported): pages {_format_pages(image_only)}."
                )
        elif total_chars == 0:
            raise ExtractionError("The document contains no extractable text.", code="no_text")

    @staticmethod
    def _title(raw: RawDocument) -> str | None:
        candidate = raw.title
        if not candidate:
            candidate = next(
                (
                    block.text
                    for page in raw.pages
                    for block in page.blocks
                    if block.kind is BlockKind.HEADING and block.level == 1
                ),
                None,
            )
        if not candidate:
            return None
        title = normalize_text(candidate).replace("\n", " ")
        return title[:_MAX_TITLE_CHARS] or None
