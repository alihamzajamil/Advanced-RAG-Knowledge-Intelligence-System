"""Upload validation.

The extension decides which format a file *claims* to be; the content must then prove it.
Checks run on the stored temporary file before anything is parsed by a document library:

* PDF: ``%PDF-`` signature in the first 1 KiB (the spec allows leading bytes).
* DOCX: a ZIP archive containing ``word/document.xml``, with bounded entry count, total
  uncompressed size and per-entry compression ratio (zip-bomb protection).
* TXT / Markdown: no NUL bytes and decodable as text (UTF-8/UTF-16 with BOM, or cp1252).
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.core.config import IngestionSettings
from app.models.document import DocumentFormat
from app.services.ingestion.errors import (
    EmptyFileError,
    FileContentMismatchError,
    FileRejectedError,
    FileTooLargeError,
    UnsupportedFileTypeError,
)

EXTENSION_FORMATS: dict[str, DocumentFormat] = {
    ".pdf": DocumentFormat.PDF,
    ".docx": DocumentFormat.DOCX,
    ".txt": DocumentFormat.TXT,
    ".md": DocumentFormat.MARKDOWN,
    ".markdown": DocumentFormat.MARKDOWN,
}

_PDF_SIGNATURE = b"%PDF-"
_ZIP_SIGNATURE = b"PK\x03\x04"
_SNIFF_BYTES = 8192
_MAX_FILENAME_LENGTH = 255
# Entries above this size are checked for a suspicious compression ratio; small files can
# legitimately compress extremely well (e.g. repetitive XML).
_RATIO_CHECK_MIN_BYTES = 1024 * 1024


def sanitize_filename(raw: str | None) -> str:
    """Return a display-safe filename: base name only, no control characters, bounded length.

    The result is only ever shown to users and stored as metadata. Files are written to disk
    under server-generated names, so this is not a path-safety measure.
    """
    name = raw or ""
    # Strip any directory components, whichever separator the client used.
    name = PureWindowsPath(PurePosixPath(name).name).name
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r"\s+", " ", name).strip().lstrip(".")
    if not name:
        return "untitled"
    if len(name) > _MAX_FILENAME_LENGTH:
        suffix = Path(name).suffix[:16]
        name = name[: _MAX_FILENAME_LENGTH - len(suffix)] + suffix
    return name


def format_for_filename(filename: str) -> DocumentFormat:
    """Map a filename's extension to a supported format."""
    suffix = Path(filename).suffix.lower()
    try:
        return EXTENSION_FORMATS[suffix]
    except KeyError:
        supported = ", ".join(sorted(EXTENSION_FORMATS))
        raise UnsupportedFileTypeError(
            f"Unsupported file type '{suffix or '(none)'}'. Supported: {supported}."
        ) from None


def decode_text(data: bytes) -> str:
    """Decode text bytes: BOM-marked UTF-8/UTF-16, then UTF-8, then Windows-1252."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252")


class FileValidator:
    """Validates a stored upload against its claimed format and the configured limits."""

    def __init__(self, settings: IngestionSettings) -> None:
        self._settings = settings

    def validate(self, path: Path, filename: str) -> DocumentFormat:
        """Return the verified format of the file at ``path``.

        Raises:
            FileRejectedError: (or a subclass) describing why the file is not acceptable.
        """
        doc_format = format_for_filename(filename)
        size = path.stat().st_size
        if size == 0:
            raise EmptyFileError("The file is empty.")
        if size > self._settings.max_upload_bytes:
            raise FileTooLargeError(
                f"The file exceeds the {self._settings.max_upload_mb:g} MB upload limit."
            )

        with path.open("rb") as handle:
            head = handle.read(_SNIFF_BYTES)

        if doc_format is DocumentFormat.PDF:
            self._check_pdf(head)
        elif doc_format is DocumentFormat.DOCX:
            self._check_docx(path, head)
        else:
            self._check_text(path, head)
        return doc_format

    @staticmethod
    def _check_pdf(head: bytes) -> None:
        if _PDF_SIGNATURE not in head[:1024]:
            raise FileContentMismatchError("The file has a .pdf extension but is not a PDF.")

    def _check_docx(self, path: Path, head: bytes) -> None:
        if not head.startswith(_ZIP_SIGNATURE):
            raise FileContentMismatchError("The file has a .docx extension but is not a DOCX.")
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
        except zipfile.BadZipFile:
            raise FileContentMismatchError("The DOCX file is corrupted.") from None

        limits = self._settings
        if len(entries) > limits.docx_max_zip_entries:
            raise FileRejectedError("The DOCX archive contains too many entries.")
        if not any(entry.filename == "word/document.xml" for entry in entries):
            raise FileContentMismatchError(
                "The file is a ZIP archive but not a Word document (word/document.xml missing)."
            )
        total = sum(entry.file_size for entry in entries)
        if total > limits.docx_max_uncompressed_bytes:
            raise FileRejectedError(
                "The DOCX expands to more than "
                f"{limits.docx_max_uncompressed_mb:g} MB when decompressed."
            )
        for entry in entries:
            if entry.file_size < _RATIO_CHECK_MIN_BYTES:
                continue
            ratio = entry.file_size / max(entry.compress_size, 1)
            if ratio > limits.docx_max_compression_ratio:
                raise FileRejectedError(
                    "The DOCX contains an entry with a suspicious compression ratio."
                )

    @staticmethod
    def _check_text(path: Path, head: bytes) -> None:
        is_utf16 = head.startswith((b"\xff\xfe", b"\xfe\xff"))
        if b"\x00" in head and not is_utf16:
            raise FileContentMismatchError("The file appears to be binary, not text.")
        try:
            decode_text(path.read_bytes())
        except UnicodeDecodeError:
            raise FileContentMismatchError("The file is not valid text.") from None
