"""Ingestion errors.

Messages are user-facing: they are returned by the API and stored on failed documents, so they
describe the problem with the file and never include internal details such as server paths.
"""

from __future__ import annotations

from app.core.errors import AppError


class FileRejectedError(AppError):
    """An uploaded file failed validation and was not stored."""

    status_code = 422
    code = "invalid_file"


class UnsupportedFileTypeError(FileRejectedError):
    status_code = 415
    code = "unsupported_file_type"


class FileTooLargeError(FileRejectedError):
    status_code = 413
    code = "file_too_large"


class EmptyFileError(FileRejectedError):
    code = "empty_file"


class FileContentMismatchError(FileRejectedError):
    """The content does not match the extension (e.g. an executable renamed to .pdf)."""

    status_code = 415
    code = "content_mismatch"


class DuplicateDocumentError(FileRejectedError):
    status_code = 409
    code = "duplicate_document"


class ExtractionError(Exception):
    """A stored document could not be turned into text. Marks the document as failed."""

    code = "extraction_failed"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
