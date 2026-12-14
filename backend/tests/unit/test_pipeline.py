"""Extraction pipeline on real generated files, per format."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import IngestionSettings
from app.models.document import DocumentFormat
from app.services.ingestion.errors import ExtractionError
from app.services.ingestion.pipeline import ExtractionPipeline
from app.services.ingestion.types import BlockKind, ExtractedDocument
from tests.documents import (
    Line,
    make_docx,
    make_encrypted_pdf,
    make_hand_formatted_docx,
    make_pdf,
    make_pdf_from_html,
)


def run(
    tmp_path: Path,
    name: str,
    data: bytes,
    doc_format: DocumentFormat,
    settings: IngestionSettings | None = None,
) -> ExtractedDocument:
    path = tmp_path / name
    path.write_bytes(data)
    return ExtractionPipeline(settings or IngestionSettings()).run(path, doc_format)


def assert_offsets_consistent(doc: ExtractedDocument) -> None:
    full = doc.text
    for page in doc.pages:
        assert full[page.char_start : page.char_start + len(page.text)] == page.text
        for block in page.blocks:
            assert page.text[block.start : block.end] == block.text
    assert doc.char_count == len(full)


def kinds(doc: ExtractedDocument) -> list[tuple[str, int | None, str]]:
    return [(b.kind.value, b.level, b.text) for p in doc.pages for b in p.blocks]


# --- PDF ------------------------------------------------------------------------------------


REPORT_PAGES = [
    [
        Line("Annual Report", size=22),
        Line("Overview", size=15),
        Line(
            "Revenue grew by 18 percent during the reporting period, driven by inter-\n"
            "national demand and better pricing in every region."
        ),
    ],
    [
        Line("Costs", size=15),
        Line("Operating costs rose because of hiring in engineering and customer support."),
        Line("Outlook", bold=True),
        Line("Management expects margins to stabilise once the migration completes."),
    ],
    [
        Line("Risks", size=15),
        Line("Currency movements and supply constraints remain the main risks for next year."),
    ],
]


@pytest.fixture
def report(tmp_path: Path) -> ExtractedDocument:
    data = make_pdf(REPORT_PAGES, header="ACME Corp - Confidential", footer_page_numbers=True)
    return run(tmp_path, "report.pdf", data, DocumentFormat.PDF)


def test_pdf_keeps_physical_page_numbers(report: ExtractedDocument) -> None:
    assert [page.number for page in report.pages] == [1, 2, 3]
    assert [page.ordinal for page in report.pages] == [0, 1, 2]


def test_pdf_detects_heading_hierarchy(report: ExtractedDocument) -> None:
    headings = [(level, text) for kind, level, text in kinds(report) if kind == "heading"]
    assert headings == [
        (1, "Annual Report"),
        (2, "Overview"),
        (2, "Costs"),
        (3, "Outlook"),
        (2, "Risks"),
    ]


def test_pdf_removes_running_header_and_page_numbers(report: ExtractedDocument) -> None:
    assert "Confidential" not in report.text
    assert "Page 1 of 3" not in report.text


def test_pdf_repairs_hyphenation(report: ExtractedDocument) -> None:
    assert "international demand" in report.pages[0].text


def test_pdf_offsets_are_consistent(report: ExtractedDocument) -> None:
    assert_offsets_consistent(report)


def test_pdf_title_from_first_heading_or_metadata(tmp_path: Path) -> None:
    data = make_pdf([[Line("Body text only, nothing large here at all.")]], title="Meta Title")
    assert run(tmp_path, "a.pdf", data, DocumentFormat.PDF).title == "Meta Title"


def test_pdf_image_only_pages_kept_with_warning(tmp_path: Path) -> None:
    pages = [[Line("Page one has real text content for indexing purposes here.")]] * 3
    doc = run(tmp_path, "a.pdf", make_pdf(pages, image_only_pages=2), DocumentFormat.PDF)
    assert [page.number for page in doc.pages] == [1, 2, 3, 4, 5]
    assert doc.pages[3].text == "" and doc.pages[4].text == ""
    assert len(doc.warnings) == 1
    assert "pages 4, 5" in doc.warnings[0]
    assert_offsets_consistent(doc)


def test_scanned_pdf_fails_with_clear_reason(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError, match="OCR is not supported") as error:
        run(tmp_path, "scan.pdf", make_pdf([], image_only_pages=3), DocumentFormat.PDF)
    assert error.value.code == "no_text"


def test_encrypted_pdf_fails(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError, match="password-protected") as error:
        run(tmp_path, "locked.pdf", make_encrypted_pdf(), DocumentFormat.PDF)
    assert error.value.code == "encrypted_pdf"


def test_pdf_page_limit(tmp_path: Path) -> None:
    pages = [[Line(f"Page {n} text that is long enough to count as content.")] for n in range(3)]
    with pytest.raises(ExtractionError) as error:
        run(
            tmp_path,
            "a.pdf",
            make_pdf(pages),
            DocumentFormat.PDF,
            IngestionSettings(max_pdf_pages=2),
        )
    assert error.value.code == "too_many_pages"


def test_corrupted_pdf_fails(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError, match="could not be opened"):
        run(tmp_path, "bad.pdf", b"%PDF-1.7\n garbage that is not a pdf", DocumentFormat.PDF)


# --- DOCX -----------------------------------------------------------------------------------


def test_docx_structure(tmp_path: Path) -> None:
    data = make_docx(
        title="Policy Handbook",
        headings=[(1, "Leave Policy"), (2, "Annual Leave")],
        paragraphs=["Employees receive 25 days of annual leave per year."],
        bullets=["Requests need two weeks notice", "Unused days carry over"],
        table=[["Grade", "Days"], ["Junior", "25"], ["Senior", "30"]],
    )
    doc = run(tmp_path, "policy.docx", data, DocumentFormat.DOCX)

    assert doc.title == "Policy Handbook"
    assert len(doc.pages) == 1
    assert doc.pages[0].number is None  # no invented page numbers
    assert kinds(doc) == [
        ("heading", 1, "Leave Policy"),
        ("heading", 2, "Annual Leave"),
        ("paragraph", None, "Employees receive 25 days of annual leave per year."),
        ("list_item", None, "Requests need two weeks notice"),
        ("list_item", None, "Unused days carry over"),
        ("table", None, "Grade | Days\nJunior | 25\nSenior | 30"),
    ]
    assert_offsets_consistent(doc)


def test_empty_docx_fails(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError) as error:
        run(tmp_path, "empty.docx", make_docx(), DocumentFormat.DOCX)
    assert error.value.code == "no_text"


# --- Markdown and text ----------------------------------------------------------------------


MARKDOWN = """---
title: ignored front matter
---
# Setup Guide

Install the **CLI** with [the installer](https://example.com).

## Steps

1. Download it
2. Run `setup --all`

```bash
# not a heading
make install
```

| Option | Default |
|--------|---------|
| port   | 8000    |
"""


def test_markdown_structure(tmp_path: Path) -> None:
    doc = run(tmp_path, "guide.md", MARKDOWN.encode(), DocumentFormat.MARKDOWN)
    assert doc.title == "Setup Guide"
    assert doc.pages[0].number is None
    assert kinds(doc) == [
        ("heading", 1, "Setup Guide"),
        ("paragraph", None, "Install the CLI with the installer."),
        ("heading", 2, "Steps"),
        ("list_item", None, "Download it"),
        ("list_item", None, "Run setup --all"),
        ("code", None, "# not a heading\nmake install"),
        ("table", None, "Option | Default\nport | 8000"),
    ]
    assert "front matter" not in doc.text
    assert_offsets_consistent(doc)


def test_text_paragraphs(tmp_path: Path) -> None:
    data = b"First paragraph\nstill first.\n\n\n  Second paragraph.  \r\n\r\nThird."
    doc = run(tmp_path, "notes.txt", data, DocumentFormat.TXT)
    assert [b.text for b in doc.pages[0].blocks] == [
        "First paragraph\nstill first.",
        "Second paragraph.",
        "Third.",
    ]
    assert all(b.kind is BlockKind.PARAGRAPH for b in doc.pages[0].blocks)
    assert doc.title is None
    assert_offsets_consistent(doc)


def test_whitespace_only_text_fails(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError):
        run(tmp_path, "blank.txt", b" \n\n\t \n", DocumentFormat.TXT)


# --- regressions found with real-world files --------------------------------------------------


def test_pdf_table_rows_become_a_table_not_headings(tmp_path: Path) -> None:
    """Table text is often set larger than body text; side-by-side cells must not be headings."""
    html = (
        "<h1>Annual Report</h1><p>" + "Revenue grew strongly this year. " * 8 + "</p>"
        "<h2>Headcount</h2><table border=1><tr><th>Team</th><th>2024</th><th>2025</th></tr>"
        "<tr><td>Engineering</td><td>210</td><td>290</td></tr>"
        "<tr><td>Support</td><td>95</td><td>135</td></tr></table>"
    )
    css = "h1{font-size:22pt} h2{font-size:15pt} p{font-size:10pt} td,th{font-size:12pt}"
    doc = run(tmp_path, "t.pdf", make_pdf_from_html(html, css), DocumentFormat.PDF)

    headings = [text for kind, _, text in kinds(doc) if kind == "heading"]
    assert headings == ["Annual Report", "Headcount"]
    tables = [text for kind, _, text in kinds(doc) if kind == "table"]
    assert len(tables) == 1
    # One line per table row; every cell's text is kept. Cell boundaries are approximate:
    # PyMuPDF may merge adjacent cells that sit close together into one line.
    rows = tables[0].splitlines()
    assert len(rows) == 3
    assert all(" | " in row for row in rows)
    for value in ("Team", "2025", "Engineering", "290", "Support", "135"):
        assert value in tables[0]
    assert_offsets_consistent(doc)


def test_hand_formatted_docx_headings_inferred_from_typography(tmp_path: Path) -> None:
    body = "Employees receive twenty five days of annual leave every calendar year. " * 2
    data = make_hand_formatted_docx(
        [
            ("Employee Handbook", 24, True),
            ("Leave Policy", 16, True),
            (body, 11, False),
            ("Carry-over rules", 11, True),
            (body, 11, False),
        ]
    )
    doc = run(tmp_path, "h.docx", data, DocumentFormat.DOCX)
    assert [(level, text) for kind, level, text in kinds(doc) if kind == "heading"] == [
        (1, "Employee Handbook"),
        (2, "Leave Policy"),
        (3, "Carry-over rules"),
    ]
    assert doc.title == "Employee Handbook"


def test_styled_docx_does_not_use_typography_fallback(tmp_path: Path) -> None:
    """When heading styles exist they are authoritative; bold body lines stay paragraphs."""
    data = make_docx(headings=[(1, "Policy")], paragraphs=["Short bold-looking line"])
    doc = run(tmp_path, "s.docx", data, DocumentFormat.DOCX)
    assert [kind for kind, _, _ in kinds(doc)] == ["heading", "paragraph"]
