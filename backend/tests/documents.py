"""Builders for test documents.

Real PDF and DOCX files are generated in code (PyMuPDF, python-docx), so tests exercise the
actual parsing libraries without binary fixtures in the repository.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass

import docx
import pymupdf


@dataclass(frozen=True)
class Line:
    text: str
    size: float = 11
    bold: bool = False


def make_pdf(
    pages: list[list[Line]],
    *,
    header: str | None = None,
    footer_page_numbers: bool = False,
    image_only_pages: int = 0,
    title: str | None = None,
) -> bytes:
    """Build a PDF. Each ``Line`` is written as its own text block, top to bottom."""
    document = pymupdf.open()
    total = len(pages) + image_only_pages
    for number, lines in enumerate(pages, start=1):
        page = document.new_page()
        if header:
            page.insert_text((72, 40), header, fontsize=8)
        y = 90.0
        for line in lines:
            font = "hebo" if line.bold else "helv"
            rect = pymupdf.Rect(72, y, 540, y + 400)
            used = page.insert_textbox(rect, line.text, fontsize=line.size, fontname=font)
            height = 400 - used if used >= 0 else line.size * 2
            y += height + line.size * 1.2
        if footer_page_numbers:
            page.insert_text((290, 810), f"Page {number} of {total}", fontsize=8)
    for _ in range(image_only_pages):
        page = document.new_page()
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        pixmap.clear_with(180)
        page.insert_image(pymupdf.Rect(100, 100, 400, 400), pixmap=pixmap)
    if title:
        document.set_metadata({"title": title})
    data: bytes = document.tobytes()
    document.close()
    return data


def make_encrypted_pdf() -> bytes:
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "secret content", fontsize=11)
    data: bytes = document.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user"
    )
    document.close()
    return data


def make_docx(
    *,
    title: str | None = None,
    headings: list[tuple[int, str]] | None = None,
    paragraphs: list[str] | None = None,
    bullets: list[str] | None = None,
    table: list[list[str]] | None = None,
) -> bytes:
    """Build a DOCX with headings, paragraphs, a bulleted list and a table, in that order."""
    document = docx.Document()
    if title:
        document.core_properties.title = title
    for level, text in headings or []:
        document.add_heading(text, level=level)
    for text in paragraphs or []:
        document.add_paragraph(text)
    for text in bullets or []:
        document.add_paragraph(text, style="List Bullet")
    if table:
        grid = document.add_table(rows=len(table), cols=len(table[0]))
        for row_index, row in enumerate(table):
            for col_index, value in enumerate(row):
                grid.cell(row_index, col_index).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def make_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def make_pdf_from_html(html: str, css: str = "") -> bytes:
    """Lay out HTML across A4 pages with PyMuPDF's layout engine (flowed text, real tables)."""
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    story = pymupdf.Story(html=html, user_css=css)
    mediabox = pymupdf.paper_rect("a4")
    content = pymupdf.Rect(mediabox.x0 + 72, mediabox.y0 + 72, mediabox.x1 - 72, mediabox.y1 - 72)
    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(content)
        story.draw(device)
        writer.end_page()
    writer.close()
    return buffer.getvalue()


def make_hand_formatted_docx(blocks: list[tuple[str, float, bool]]) -> bytes:
    """DOCX using only the Normal style with direct run formatting: (text, size_pt, bold)."""
    from docx.shared import Pt

    document = docx.Document()
    for text, size, bold in blocks:
        run = document.add_paragraph().add_run(text)
        run.font.size = Pt(size)
        run.bold = bold
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
