"""Evaluation runs through the API: queued in the database, executed one at a time.

Runs execute on a single background thread against isolated environments (their own database,
vector index and uploads under ``data/evaluation-work/<run id>``, deleted afterwards), so the
user's knowledge bases are never touched. Model instances are shared with the API: an answer
evaluation occupies llama-server (one slot), so interactive questions wait while it runs.
"""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.database.types import utcnow
from app.models.evaluation import EvaluationRun
from app.services.chunking.chunker import DocumentChunker
from app.services.container import lazy_embedder
from app.services.embeddings.base import Embedder
from app.services.evaluation.config import ExperimentConfig, load_experiment
from app.services.evaluation.dataset import EvalDataset, load_dataset
from app.services.evaluation.experiment import run_experiment
from app.services.evaluation.report import render_report
from app.services.evaluation.runner import EvaluationError, ExperimentRunner
from app.services.llm.client import LLMClient
from app.services.reranking.cross_encoder import Reranker

logger = get_logger(__name__)

QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED = (
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
)
FINISHED = (COMPLETED, FAILED, CANCELLED)


class InvalidExperimentError(AppError):
    status_code = 422
    code = "invalid_experiment"


class _CancelledError(Exception):
    pass


@dataclass(frozen=True)
class DatasetInfo:
    file: str
    name: str
    description: str
    questions: int
    answerable: int
    documents: list[str]


@dataclass(frozen=True)
class PresetInfo:
    file: str
    config: ExperimentConfig


class EvaluationService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Settings,
        *,
        embedder: Callable[[], Embedder],
        reranker: Callable[[], Reranker],
        llm: LLMClient,
        chunker: DocumentChunker | None = None,
        runner_factory: Callable[..., ExperimentRunner] = ExperimentRunner,
    ) -> None:
        self._sessions = session_factory
        self._settings = settings
        self._embedder = embedder
        self._reranker = reranker
        self._llm = llm
        # A replacement chunker (tests) is shared by every environment; by default each
        # environment builds the chunker for its own embedding model's tokenizer.
        self._chunker = chunker
        self._runner_factory = runner_factory
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._cancel: set[str] = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def root(self) -> Path:
        return self._settings.evaluation.dir.resolve()

    # --- datasets and presets ------------------------------------------------------------------

    def _inside(self, path: Path, folder: str) -> Path:
        resolved = path.resolve()
        base = (self.root / folder).resolve()
        if not resolved.is_relative_to(base):
            raise InvalidExperimentError(f"Paths must stay inside evaluation/{folder}/")
        return resolved

    def list_datasets(self) -> list[DatasetInfo]:
        out = []
        for path in sorted((self.root / "datasets").glob("*.json")):
            dataset = load_dataset(path)
            out.append(
                DatasetInfo(
                    file=f"evaluation/datasets/{path.name}",
                    name=dataset.name,
                    description=dataset.description,
                    questions=len(dataset.questions),
                    answerable=sum(q.answerable for q in dataset.questions),
                    documents=sorted(dataset.documents()),
                )
            )
        return out

    def list_presets(self) -> list[PresetInfo]:
        return [
            PresetInfo(f"evaluation/configs/{p.name}", load_experiment(p))
            for p in sorted((self.root / "configs").glob("*.json"))
        ]

    def _dataset(self, config: ExperimentConfig) -> EvalDataset:
        # Dataset paths are written relative to the repository root ("evaluation/datasets/...").
        path = self._inside(self.root.parent / config.dataset, "datasets")
        if not path.is_file():
            raise InvalidExperimentError(f"Dataset not found: {config.dataset}")
        try:
            dataset = load_dataset(path)
        except (ValidationError, json.JSONDecodeError) as exc:
            raise InvalidExperimentError(f"Invalid dataset {config.dataset}: {exc}") from exc
        self._inside(dataset.corpus_dir(self.root.parent), "corpus")
        return dataset

    # --- runs ----------------------------------------------------------------------------------

    def create(self, config: ExperimentConfig) -> EvaluationRun:
        if config.retrieval is None and config.answers is None:
            raise InvalidExperimentError("The experiment has neither a retrieval nor answer plan")
        dataset = self._dataset(config)
        if config.answers and config.answers.questions:
            known = {q.id for q in dataset.questions}
            unknown = sorted(set(config.answers.questions) - known)
            if unknown:
                raise InvalidExperimentError(f"Unknown question ids: {unknown}")
        with self._sessions.begin() as session:
            run = EvaluationRun(
                name=config.name, status=QUEUED, config=config.model_dump(mode="json")
            )
            session.add(run)
            session.flush()
            session.expunge(run)
        self._wake.set()
        return run

    def list_runs(self) -> list[EvaluationRun]:
        with self._sessions() as session:
            return list(
                session.scalars(
                    select(EvaluationRun).order_by(
                        EvaluationRun.created_at.desc(), EvaluationRun.id
                    )
                )
            )

    def get(self, run_id: str) -> EvaluationRun:
        with self._sessions() as session:
            run = session.get(EvaluationRun, run_id)
            if run is None:
                raise NotFoundError(f"Evaluation run {run_id} not found")
            return run

    def cancel(self, run_id: str) -> EvaluationRun:
        with self._sessions.begin() as session:
            run = session.get(EvaluationRun, run_id)
            if run is None:
                raise NotFoundError(f"Evaluation run {run_id} not found")
            if run.status in FINISHED:
                raise ConflictError(f"Evaluation run is already {run.status}")
            if run.status == QUEUED:
                run.status, run.finished_at = CANCELLED, utcnow()
            else:
                with self._lock:
                    self._cancel.add(run_id)
        return self.get(run_id)

    def delete(self, run_id: str) -> None:
        with self._sessions.begin() as session:
            run = session.get(EvaluationRun, run_id)
            if run is None:
                raise NotFoundError(f"Evaluation run {run_id} not found")
            if run.status == RUNNING:
                raise ConflictError("Cancel the run before deleting it")
            session.delete(run)

    # --- execution -----------------------------------------------------------------------------

    def start(self) -> None:
        """Mark runs interrupted by a shutdown as failed, then start the worker thread."""
        with self._sessions.begin() as session:
            session.execute(
                update(EvaluationRun)
                .where(EvaluationRun.status == RUNNING)
                .values(
                    status=FAILED, error="Interrupted by a server restart", finished_at=utcnow()
                )
            )
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        with self._lock:
            self._cancel.discard("*")
        self._thread = threading.Thread(target=self._loop, name="evaluation", daemon=True)
        self._thread.start()
        self._wake.set()

    def stop(self, timeout_s: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        with self._lock:
            # Ask a running evaluation to stop at its next progress point.
            if self._thread is not None:
                self._cancel.add("*")
        if self._thread is not None:
            self._thread.join(timeout_s)
            self._thread = None

    def run_pending(self) -> None:
        """Execute queued runs until none is left (the worker thread's body; tests call it)."""
        while not self._stop.is_set():
            with self._sessions.begin() as session:
                run = session.scalars(
                    select(EvaluationRun)
                    .where(EvaluationRun.status == QUEUED)
                    .order_by(EvaluationRun.created_at, EvaluationRun.id)
                    .limit(1)
                ).first()
                if run is None:
                    return
                run.status, run.started_at = RUNNING, utcnow()
                run_id, config = run.id, ExperimentConfig.model_validate(run.config)
            self._execute(run_id, config)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(5.0)
            self._wake.clear()
            try:
                self.run_pending()
            except Exception:
                logger.exception("evaluation.worker_crashed")

    def _set(self, run_id: str, **values: Any) -> None:
        with self._sessions.begin() as session:
            session.execute(
                update(EvaluationRun).where(EvaluationRun.id == run_id).values(**values)
            )

    def _execute(self, run_id: str, config: ExperimentConfig) -> None:
        work_dir = self._settings.evaluation_work_dir / run_id
        started = utcnow()
        default_model = self._settings.embedding.model_name

        def embedder_factory(settings: Settings) -> Embedder:
            if settings.embedding.model_name == default_model:
                return self._embedder()
            return lazy_embedder(settings)()

        def progress(stage: str, done: int, total: int) -> None:
            with self._lock:
                if run_id in self._cancel or "*" in self._cancel:
                    raise _CancelledError
            if (utcnow() - started).total_seconds() > self._settings.evaluation.max_run_s:
                raise EvaluationError("The run exceeded the configured time limit")
            self._set(run_id, progress={"stage": stage, "done": done, "total": total})

        logger.info("evaluation.started", run_id=run_id, name=config.name)
        runner = self._runner_factory(
            self._settings,
            repo_root=self.root.parent,
            work_dir=work_dir,
            embedder_factory=embedder_factory,
            chunker_factory=(lambda _s, _e: self._chunker) if self._chunker else None,
            reranker=self._reranker(),
            llm=self._llm,
            progress=progress,
        )
        outcome: dict[str, Any]
        try:
            dataset = self._dataset(config)
            result = run_experiment(config, dataset, runner)
        except _CancelledError:
            outcome = {"status": CANCELLED}
            logger.info("evaluation.cancelled", run_id=run_id)
        except AppError as exc:
            detail = f"{exc.message}: {exc.details}" if exc.details else exc.message
            outcome = {"status": FAILED, "error": detail}
            logger.warning("evaluation.failed", run_id=run_id, error=exc.message)
        except Exception as exc:
            outcome = {"status": FAILED, "error": f"{type(exc).__name__}: {exc}"}
            logger.exception("evaluation.crashed", run_id=run_id)
        else:
            outcome = {
                "status": COMPLETED,
                "result": json.loads(json.dumps(result, default=str)),
                "report": render_report(result),
            }
            logger.info("evaluation.completed", run_id=run_id, duration_s=result["duration_s"])
        finally:
            runner.close()
            shutil.rmtree(work_dir, ignore_errors=True)
            with self._lock:
                self._cancel.discard(run_id)
        # Recorded last, so a finished run never still has files in the work directory.
        self._set(run_id, finished_at=utcnow(), **outcome)
