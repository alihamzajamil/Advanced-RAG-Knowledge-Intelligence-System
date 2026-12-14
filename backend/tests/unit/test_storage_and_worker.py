from __future__ import annotations

import hashlib
import io
import threading
from pathlib import Path

import pytest

from app.services.ingestion.errors import FileTooLargeError
from app.services.ingestion.storage import FileStorage
from app.services.ingestion.worker import IngestionWorker

# --- storage --------------------------------------------------------------------------------


def test_stage_hashes_and_commits(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path)
    data = b"hello world" * 1000
    staged = storage.stage(io.BytesIO(data), max_bytes=1_000_000)

    assert staged.size_bytes == len(data)
    assert staged.sha256 == hashlib.sha256(data).hexdigest()

    storage.commit(staged, "kb1/doc1.pdf")
    assert storage.path_for("kb1/doc1.pdf").read_bytes() == data
    assert not staged.path.exists()


def test_stage_stops_at_size_limit_and_cleans_up(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path)
    with pytest.raises(FileTooLargeError):
        storage.stage(io.BytesIO(b"x" * 5000), max_bytes=1000)
    assert list((tmp_path / ".staging").iterdir()) == []


@pytest.mark.parametrize(
    "key",
    [
        "../etc/passwd",
        "kb/../../x",
        "/abs/path.pdf",
        "kb/doc/extra.pdf",
        "kb/.hidden",
        "KB/doc.pdf",
        "kb/",
        ".staging/x.upload",
    ],
)
def test_path_for_rejects_non_generated_keys(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="invalid storage key"):
        FileStorage(tmp_path).path_for(key)


def test_delete_collection_removes_directory(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path)
    storage.commit(storage.stage(io.BytesIO(b"a"), max_bytes=10), "kb1/a.txt")
    storage.commit(storage.stage(io.BytesIO(b"b"), max_bytes=10), "kb2/b.txt")
    storage.delete_collection("kb1")
    assert not (tmp_path / "kb1").exists()
    assert (tmp_path / "kb2" / "b.txt").exists()


# --- worker ---------------------------------------------------------------------------------


def test_worker_processes_submitted_ids() -> None:
    handled: list[str] = []
    worker = IngestionWorker(handled.append, threads=2)
    worker.start()
    try:
        for index in range(10):
            worker.submit(f"doc{index}")
        assert worker.wait_until_idle(5)
    finally:
        worker.stop()
    assert sorted(handled) == sorted(f"doc{index}" for index in range(10))
    assert not worker.running


def test_worker_survives_handler_exceptions() -> None:
    handled: list[str] = []

    def handler(document_id: str) -> None:
        if document_id == "bad":
            raise RuntimeError("boom")
        handled.append(document_id)

    worker = IngestionWorker(handler)
    worker.start()
    try:
        worker.submit("bad")
        worker.submit("good")
        assert worker.wait_until_idle(5)
    finally:
        worker.stop()
    assert handled == ["good"]


def test_wait_until_idle_times_out() -> None:
    release = threading.Event()
    worker = IngestionWorker(lambda _id: release.wait(5))
    worker.start()
    try:
        worker.submit("slow")
        assert worker.wait_until_idle(0.2) is False
        release.set()
        assert worker.wait_until_idle(5) is True
    finally:
        worker.stop()
