from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import IngestionSettings
from app.models.document import DocumentFormat
from app.services.ingestion.errors import (
    EmptyFileError,
    FileContentMismatchError,
    FileRejectedError,
    FileTooLargeError,
    UnsupportedFileTypeError,
)
from app.services.ingestion.validation import (
    FileValidator,
    decode_text,
    format_for_filename,
    sanitize_filename,
)
from tests.documents import Line, make_docx, make_pdf, make_zip


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


@pytest.fixture
def validator() -> FileValidator:
    return FileValidator(IngestionSettings())


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd.txt", "passwd.txt"),
        ("C:\\Users\\me\\notes.md", "notes.md"),
        ("bad\x00na\x1bme.txt", "badname.txt"),
        ("  spaced   out  .md", "spaced out .md"),
        (".hidden.txt", "hidden.txt"),
        ("", "untitled"),
        (None, "untitled"),
    ],
)
def test_sanitize_filename(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_sanitize_filename_bounds_length_and_keeps_extension() -> None:
    name = sanitize_filename("a" * 400 + ".pdf")
    assert len(name) == 255
    assert name.endswith(".pdf")


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("a.pdf", DocumentFormat.PDF),
        ("A.PDF", DocumentFormat.PDF),
        ("a.docx", DocumentFormat.DOCX),
        ("a.txt", DocumentFormat.TXT),
        ("a.md", DocumentFormat.MARKDOWN),
        ("a.markdown", DocumentFormat.MARKDOWN),
    ],
)
def test_format_for_filename(filename: str, expected: DocumentFormat) -> None:
    assert format_for_filename(filename) is expected


@pytest.mark.parametrize("filename", ["a.exe", "a.doc", "noextension", "a.pdf.zip"])
def test_unsupported_extensions(filename: str) -> None:
    with pytest.raises(UnsupportedFileTypeError):
        format_for_filename(filename)


def test_valid_files_pass(tmp_path: Path, validator: FileValidator) -> None:
    pdf = write(tmp_path, "a.pdf", make_pdf([[Line("hello")]]))
    docx_file = write(tmp_path, "a.docx", make_docx(paragraphs=["hello"]))
    txt = write(tmp_path, "a.txt", "héllo wörld".encode())
    md = write(tmp_path, "a.md", b"# Title\n\nBody")
    assert validator.validate(pdf, "a.pdf") is DocumentFormat.PDF
    assert validator.validate(docx_file, "a.docx") is DocumentFormat.DOCX
    assert validator.validate(txt, "a.txt") is DocumentFormat.TXT
    assert validator.validate(md, "a.md") is DocumentFormat.MARKDOWN


def test_empty_file_rejected(tmp_path: Path, validator: FileValidator) -> None:
    with pytest.raises(EmptyFileError):
        validator.validate(write(tmp_path, "a.txt", b""), "a.txt")


def test_oversized_file_rejected(tmp_path: Path) -> None:
    validator = FileValidator(IngestionSettings(max_upload_mb=0.001))
    with pytest.raises(FileTooLargeError):
        validator.validate(write(tmp_path, "a.txt", b"x" * 2048), "a.txt")


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("fake.pdf", b"MZ\x90\x00 this is an executable"),
        ("fake.docx", b"%PDF-1.7 not a zip"),
        ("fake.txt", b"\x00\x01\x02binary\x00"),
        ("fake.md", b"text with a NUL\x00 byte"),
    ],
)
def test_content_must_match_extension(
    tmp_path: Path, validator: FileValidator, filename: str, data: bytes
) -> None:
    with pytest.raises(FileContentMismatchError):
        validator.validate(write(tmp_path, filename, data), filename)


def test_zip_that_is_not_a_word_document_rejected(tmp_path: Path, validator: FileValidator) -> None:
    data = make_zip({"hello.txt": b"just a zip"})
    with pytest.raises(FileContentMismatchError, match=r"word/document\.xml"):
        validator.validate(write(tmp_path, "a.docx", data), "a.docx")


def test_docx_zip_bomb_rejected_by_total_size(tmp_path: Path) -> None:
    validator = FileValidator(IngestionSettings(docx_max_uncompressed_mb=1))
    data = make_zip({"word/document.xml": b"<w/>", "word/media/big.bin": b"\x00" * 3_000_000})
    with pytest.raises(FileRejectedError, match="expands to more than"):
        validator.validate(write(tmp_path, "a.docx", data), "a.docx")


def test_docx_zip_bomb_rejected_by_compression_ratio(tmp_path: Path) -> None:
    validator = FileValidator(IngestionSettings(docx_max_compression_ratio=50))
    data = make_zip({"word/document.xml": b"<w/>", "word/media/big.bin": b"\x00" * 3_000_000})
    with pytest.raises(FileRejectedError, match="compression ratio"):
        validator.validate(write(tmp_path, "a.docx", data), "a.docx")


def test_docx_with_too_many_entries_rejected(tmp_path: Path) -> None:
    validator = FileValidator(IngestionSettings(docx_max_zip_entries=5))
    entries = {"word/document.xml": b"<w/>"} | {f"f{i}.xml": b"x" for i in range(10)}
    with pytest.raises(FileRejectedError, match="too many entries"):
        validator.validate(write(tmp_path, "a.docx", make_zip(entries)), "a.docx")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"\xef\xbb\xbfhello", "hello"),
        ("héllo".encode("utf-16"), "héllo"),
        ("naïve café".encode(), "naïve café"),
        ("smart \u201cquotes\u201d".encode("cp1252"), "smart \u201cquotes\u201d"),
    ],
)
def test_decode_text(data: bytes, expected: str) -> None:
    assert decode_text(data) == expected


def test_utf16_text_file_is_accepted(tmp_path: Path, validator: FileValidator) -> None:
    path = write(tmp_path, "a.txt", "hello world".encode("utf-16"))
    assert validator.validate(path, "a.txt") is DocumentFormat.TXT
