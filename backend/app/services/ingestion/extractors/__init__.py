"""Format-specific text extractors.

Each extractor turns a stored file into a :class:`~app.services.ingestion.types.RawDocument`.
They do not clean text or compute offsets; that is shared work done by the pipeline.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from app.core.config import IngestionSettings
from app.models.document import DocumentFormat
from app.services.ingestion.types import RawDocument


class Extractor(Protocol):
    def extract(self, path: Path) -> RawDocument: ...


def get_extractor(doc_format: DocumentFormat, settings: IngestionSettings) -> Extractor:
    """Return the extractor for ``doc_format``."""
    # Imported lazily so importing the package does not load every parsing library.
    if doc_format is DocumentFormat.PDF:
        from app.services.ingestion.extractors.pdf import PdfExtractor

        return PdfExtractor(max_pages=settings.max_pdf_pages)
    if doc_format is DocumentFormat.DOCX:
        from app.services.ingestion.extractors.docx import DocxExtractor

        return DocxExtractor()
    if doc_format is DocumentFormat.MARKDOWN:
        from app.services.ingestion.extractors.markdown import MarkdownExtractor

        return MarkdownExtractor()
    from app.services.ingestion.extractors.text import TextExtractor

    return TextExtractor()
