"""In-process background worker for document processing.

A small thread pool consumes document ids from a queue. Threads (not asyncio tasks) are used
because extraction, and later embedding, are CPU-bound library calls that would block the event
loop. Job state lives in the database, not the queue: the handler claims a document atomically
(``queued`` -> ``processing``), so duplicate submissions are harmless, and documents left queued
or interrupted by a restart are re-submitted at startup.

This is deliberately simpler than an external queue (Celery/RQ + Redis): one process, no extra
service, adequate for a single-user local deployment. See docs/decisions.md (ADR-006).
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable

from app.core.logging import get_logger

logger = get_logger(__name__)

_POLL_INTERVAL_S = 0.2


class IngestionWorker:
    def __init__(self, handler: Callable[[str], None], *, threads: int = 1) -> None:
        self._handler = handler
        self._thread_count = threads
        self._queue: queue.Queue[str] = queue.Queue()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    @property
    def running(self) -> bool:
        return any(thread.is_alive() for thread in self._threads)

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._threads = [
            threading.Thread(target=self._run, name=f"ingestion-{index}", daemon=True)
            for index in range(self._thread_count)
        ]
        for thread in self._threads:
            thread.start()
        logger.info("ingestion.worker_started", threads=self._thread_count)

    def stop(self, timeout_s: float = 10.0) -> None:
        """Stop after the current documents finish; queued ids are recovered at next startup."""
        self._stop.set()
        deadline = time.monotonic() + timeout_s
        for thread in self._threads:
            thread.join(max(deadline - time.monotonic(), 0))
        self._threads = []
        logger.info("ingestion.worker_stopped")

    def submit(self, document_id: str) -> None:
        self._queue.put(document_id)

    def wait_until_idle(self, timeout_s: float) -> bool:
        """Block until every submitted id has been handled. Returns ``False`` on timeout."""
        deadline = time.monotonic() + timeout_s
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._queue.all_tasks_done.wait(remaining)
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                document_id = self._queue.get(timeout=_POLL_INTERVAL_S)
            except queue.Empty:
                continue
            try:
                self._handler(document_id)
            except Exception:
                # The handler records failures on the document; this only guards the thread.
                logger.exception("ingestion.worker_handler_crashed", document_id=document_id)
            finally:
                self._queue.task_done()
