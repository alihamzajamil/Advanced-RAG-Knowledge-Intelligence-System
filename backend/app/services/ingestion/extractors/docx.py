"""DOCX extraction with python-docx.

Body paragraphs and tables are read in document order. Structure comes from Word's own
semantics: ``Heading N`` / ``Title`` styles are headings, numbered or ``List`` styles are list
items. Page headers and footers are not part of the body and are skipped.

Many documents are formatted by hand instead (bold, larger text, plain "Normal" style). For those,
each paragraph also records its effective font size and boldness, and the pipeline falls back to
the same typography-based heading detection used for PDFs.

DOCX files carry no reliable page numbers (pagination is computed by the rendering application),
so the whole document becomes a single unpaginated segment.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import docx
from docx.document import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.styles.style import CharacterStyle
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.models.document import DocumentFormat
from app.services.ingestion.errors import ExtractionError
from app.services.ingestion.types import BlockKind, RawBlock, RawDocument, RawPage

_HEADING_STYLE = re.compile(r"^heading\s+(\d)$", re.IGNORECASE)


def _style_chain(style: object) -> list[CharacterStyle]:
    """The style and its ancestors (``base_style``), nearest first."""
    chain: list[CharacterStyle] = []
    while isinstance(style, CharacterStyle) and style not in chain:
        chain.append(style)
        style = style.base_style
    return chain


def _typography(paragraph: Paragraph, default_size: float | None) -> tuple[float | None, bool]:
    """Dominant font size (points) and whether all visible text is bold.

    Word resolves formatting run -> paragraph style -> its base styles -> document default;
    the same order is followed here.
    """
    styles = _style_chain(paragraph.style)
    style_size = next((st.font.size.pt for st in styles if st.font.size is not None), None)
    style_bold = next((st.font.bold for st in styles if st.font.bold is not None), False)
    sizes: Counter[float] = Counter()
    all_bold = True
    for run in paragraph.runs:
        visible = len(run.text.strip())
        if not visible:
            continue
        size = run.font.size.pt if run.font.size is not None else style_size or default_size
        if size is not None:
            sizes[size] += visible
        if not (run.bold if run.bold is not None else style_bold):
            all_bold = False
    return (sizes.most_common(1)[0][0] if sizes else style_size or default_size), all_bold


def _paragraph_block(paragraph: Paragraph, default_size: float | None) -> RawBlock | None:
    text = paragraph.text
    if not text.strip():
        return None
    style_name = (paragraph.style.name if paragraph.style is not None else "") or ""
    heading = _HEADING_STYLE.match(style_name.strip())
    if heading:
        return RawBlock(text=text, kind=BlockKind.HEADING, level=min(int(heading.group(1)), 6))
    if style_name.strip().lower() == "title":
        return RawBlock(text=text, kind=BlockKind.HEADING, level=1)
    properties = paragraph._p.pPr
    is_numbered = properties is not None and properties.numPr is not None
    if is_numbered or "list" in style_name.lower():
        return RawBlock(text=text, kind=BlockKind.LIST_ITEM)
    font_size, bold = _typography(paragraph, default_size)
    return RawBlock(text=text, font_size=font_size, bold=bold)


def _table_block(table: Table) -> RawBlock | None:
    rows: list[str] = []
    for row in table.rows:
        cells: list[str] = []
        for cell in row.cells:
            value = " ".join(cell.text.split())
            # Merged cells are reported once per grid column; keep one copy.
            if not cells or cells[-1] != value:
                cells.append(value)
        if any(cells):
            rows.append(" | ".join(cells))
    if not rows:
        return None
    return RawBlock(text="\n".join(rows), kind=BlockKind.TABLE, line_count=len(rows))


class DocxExtractor:
    def extract(self, path: Path) -> RawDocument:
        try:
            document: DocxDocument = docx.Document(str(path))
        except Exception as exc:
            raise ExtractionError("The DOCX could not be opened; it may be corrupted.") from exc

        normal = next((st for st in document.styles if st.name == "Normal"), None)
        default_size = (
            normal.font.size.pt if normal is not None and normal.font.size is not None else None
        )
        blocks: list[RawBlock] = []
        for element in document.element.body.iterchildren():
            block: RawBlock | None = None
            if isinstance(element, CT_P):
                block = _paragraph_block(Paragraph(element, document), default_size)
            elif isinstance(element, CT_Tbl):
                block = _table_block(Table(element, document))
            if block is not None:
                blocks.append(block)

        title = (document.core_properties.title or "").strip() or None
        return RawDocument(
            format=DocumentFormat.DOCX, pages=[RawPage(number=None, blocks=blocks)], title=title
        )
