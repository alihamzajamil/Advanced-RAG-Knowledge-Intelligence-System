"""Plain-text extraction: paragraphs are separated by blank lines.

Plain text has no reliable structure markers, so no headings are inferred; the document is a
single unpaginated segment of paragraphs.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.models.document import DocumentFormat
from app.services.ingestion.types import RawBlock, RawDocument, RawPage
from app.services.ingestion.validation import decode_text

_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n")


class TextExtractor:
    def extract(self, path: Path) -> RawDocument:
        text = decode_text(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")
        blocks = [
            RawBlock(text=part, line_count=part.count("\n") + 1)
            for part in _PARAGRAPH_BREAK.split(text)
            if part.strip()
        ]
        return RawDocument(format=DocumentFormat.TXT, pages=[RawPage(number=None, blocks=blocks)])
