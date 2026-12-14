"""Local file storage for uploaded originals.

Files are stored under server-generated keys (``<kb_id>/<doc_id>.<ext>``), so user-supplied
filenames never reach the filesystem. Uploads are streamed to a temporary file in the same
directory tree while being hashed and size-checked, then atomically moved into place.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.services.ingestion.errors import FileTooLargeError

_CHUNK_SIZE = 1024 * 1024
_KEY_PART_ALPHABET = set("abcdefghijklmnopqrstuvwxyz0123456789.")


@dataclass(frozen=True)
class StagedFile:
    """An upload written to a temporary location, not yet committed."""

    path: Path
    size_bytes: int
    sha256: str


class FileStorage:
    """Stores originals under ``root``; all paths are derived from validated keys."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._staging = root / ".staging"

    def ensure_dirs(self) -> None:
        self._staging.mkdir(parents=True, exist_ok=True)

    def stage(self, stream: BinaryIO, *, max_bytes: int) -> StagedFile:
        """Copy ``stream`` to a temporary file, hashing it and enforcing ``max_bytes``.

        The copy stops as soon as the limit is exceeded, so an oversized upload is never
        fully written to disk.
        """
        self.ensure_dirs()
        digest = hashlib.sha256()
        size = 0
        fd, tmp_name = tempfile.mkstemp(dir=self._staging, suffix=".upload")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                while chunk := stream.read(_CHUNK_SIZE):
                    size += len(chunk)
                    if size > max_bytes:
                        raise FileTooLargeError(
                            f"The file exceeds the {max_bytes / (1024 * 1024):g} MB upload limit."
                        )
                    digest.update(chunk)
                    out.write(chunk)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return StagedFile(path=tmp_path, size_bytes=size, sha256=digest.hexdigest())

    def commit(self, staged: StagedFile, key: str) -> None:
        """Move a staged file to its permanent key."""
        target = self.path_for(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged.path.replace(target)

    def discard(self, staged: StagedFile) -> None:
        staged.path.unlink(missing_ok=True)

    def path_for(self, key: str) -> Path:
        """Resolve a storage key to a path, refusing anything that is not a generated key."""
        parts = key.split("/")
        if len(parts) != 2 or not all(
            part and set(part) <= _KEY_PART_ALPHABET and not part.startswith(".") for part in parts
        ):
            raise ValueError(f"invalid storage key: {key!r}")
        return self._root / parts[0] / parts[1]

    def delete(self, key: str) -> None:
        self.path_for(key).unlink(missing_ok=True)

    def delete_collection(self, collection_id: str) -> None:
        """Remove every file stored for a knowledge base."""
        directory = self.path_for(f"{collection_id}/placeholder").parent
        shutil.rmtree(directory, ignore_errors=True)

    @staticmethod
    def make_key(collection_id: str, document_id: str, extension: str) -> str:
        return f"{collection_id}/{document_id}{extension.lower()}"
