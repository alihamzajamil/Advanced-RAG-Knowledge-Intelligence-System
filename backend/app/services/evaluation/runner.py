"""Runs an experiment: index the corpus per setup, then evaluate retrieval and answer variants.

Each embedding setup gets its own isolated environment (database, vector store, uploads) in a
work directory, built with the same service container as the API. The production pipeline is
evaluated, not a re-implementation of it.
"""

from __future__ import annotations

import io
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.database.migrations import upgrade_to_head
from app.models.document import Document, DocumentPage, DocumentStatus
from app.services.chunking.chunker import DocumentChunker
from app.services.container import Services, build_services, lazy_embedder
from app.services.embeddings.base import Embedder
from app.services.evaluation.config import (
    AnswerVariant,
    ExperimentConfig,
    IndexSetup,
    RetrievalVariant,
)
from app.services.evaluation.dataset import EvalDataset, EvalQuestion
from app.services.evaluation.matching import (
    COVERAGE_THRESHOLD,
    DocumentText,
    PageRange,
    Span,
    coverage,
    is_relevant,
    locate,
)
from app.services.evaluation.metrics import (
    RankedChunk,
    cosine,
    key_fact_recall,
    retrieval_metrics,
)
from app.services.generation.context import Source
from app.services.ingestion.service import IncomingFile
from app.services.llm.client import LLMClient
from app.services.reranking.cross_encoder import Reranker

logger = get_logger(__name__)

ProgressCallback = Callable[[str, int, int], None]


class EvaluationError(AppError):
    status_code = 422
    code = "evaluation_failed"


@dataclass
class IndexedCorpus:
    setup: IndexSetup
    services: Services
    knowledge_base_id: str
    documents: dict[str, DocumentText]  # by file name
    evidence: dict[str, list[Span]]  # by question id
    labelled_pages: dict[str, set[tuple[str, int]]]
    chunk_count: int
    indexing_ms: float


@dataclass
class QuestionRetrieval:
    question_id: str
    answerable: bool
    tags: list[str]
    metrics: dict[str, float]
    top_rerank_score: float | None
    latency_ms: float
    ranking: list[dict[str, Any]] = field(default_factory=list)
    question: str = ""  # the question text, for reading results without the dataset


@dataclass
class QuestionAnswer:
    question_id: str
    answerable: bool
    tags: list[str]
    record: dict[str, Any]


def _environment_key(setup: IndexSetup) -> tuple[str | None, bool | None]:
    return setup.embedding_model, setup.contextual_headers


class ExperimentRunner:
    def __init__(
        self,
        settings: Settings,
        *,
        repo_root: Path,
        work_dir: Path,
        embedder_factory: Callable[[Settings], Embedder] | None = None,
        chunker_factory: Callable[[Settings, Embedder], DocumentChunker] | None = None,
        reranker: Reranker | None = None,
        llm: LLMClient | None = None,
        progress: ProgressCallback | None = None,
    ) -> None:
        self._settings = settings
        self._repo_root = repo_root
        self._work_dir = work_dir
        self._embedder_factory = embedder_factory or (lambda s: lazy_embedder(s)())
        self._chunker_factory = chunker_factory
        self._reranker = reranker
        self._llm = llm
        self._progress = progress or (lambda stage, done, total: None)
        self._environments: dict[tuple[str | None, bool | None], Services] = {}
        self._embedders: dict[str, Embedder] = {}
        self._corpora: dict[str, IndexedCorpus] = {}

    def report_progress(self, stage: str, done: int, total: int) -> None:
        self._progress(stage, done, total)

    # --- environments and indexing ------------------------------------------------------------

    def close(self) -> None:
        for services in self._environments.values():
            services.close()
        self._environments.clear()
        self._corpora.clear()

    def _environment(self, setup: IndexSetup) -> Services:
        key = _environment_key(setup)
        if key in self._environments:
            return self._environments[key]
        base = self._settings
        embedding = base.embedding.model_copy(
            update={
                k: v
                for k, v in {
                    "model_name": setup.embedding_model,
                    "contextual_headers": setup.contextual_headers,
                }.items()
                if v is not None
            }
        )
        data_dir = self._work_dir / f"env{len(self._environments)}"
        settings = base.model_copy(
            update={
                "data_dir": data_dir,
                "database_url": f"sqlite:///{data_dir / 'rag.db'}",
                "embedding": embedding,
                "vector_store": base.vector_store.model_copy(update={"url": None}),
            }
        )
        data_dir.mkdir(parents=True, exist_ok=True)
        upgrade_to_head(settings.database_url)  # a fresh, private database for this environment
        model = embedding.model_name
        if model not in self._embedders:
            self._embedders[model] = self._embedder_factory(settings)
        embedder = self._embedders[model]
        services = build_services(
            settings,
            embedder=embedder,
            chunker=self._chunker_factory(settings, embedder) if self._chunker_factory else None,
            reranker=self._reranker,
            llm=self._llm,
        )
        services.start()
        self._environments[key] = services
        return services

    def index(self, dataset: EvalDataset, setup: IndexSetup) -> IndexedCorpus:
        key = setup.key()
        if key in self._corpora:
            return self._corpora[key]
        self._progress(f"indexing: {setup.label()}", 0, 1)
        services = self._environment(setup)
        corpus_dir = dataset.corpus_dir(self._repo_root)
        files = sorted(
            p for p in corpus_dir.iterdir() if p.is_file() and not p.name.startswith(".")
        )
        missing = dataset.documents() - {p.name for p in files}
        if missing:
            raise EvaluationError(f"Evidence refers to files not in the corpus: {sorted(missing)}")

        start = time.perf_counter()
        kb = services.knowledge_base_service.create(
            f"eval-{len(self._corpora)}", setup.label(), setup.chunking
        ).knowledge_base
        result = services.document_service.upload(
            kb.id, [IncomingFile(p.name, io.BytesIO(p.read_bytes())) for p in files]
        )
        if result.rejected:
            raise EvaluationError(
                "Corpus files were rejected", details=[r.__dict__ for r in result.rejected]
            )
        if not services.ingestion_worker.wait_until_idle(600):
            raise EvaluationError("Indexing the corpus timed out")
        indexing_ms = round((time.perf_counter() - start) * 1000, 1)

        documents: dict[str, DocumentText] = {}
        with services.session_factory() as session:
            rows = session.scalars(
                select(Document).where(Document.knowledge_base_id == kb.id)
            ).all()
            failed = [
                (d.filename, d.error_message) for d in rows if d.status != DocumentStatus.READY
            ]
            if failed:
                raise EvaluationError("Corpus documents failed to process", details=failed)
            chunk_count = sum(d.chunk_count or 0 for d in rows)
            for document in rows:
                pages = session.scalars(
                    select(DocumentPage)
                    .where(DocumentPage.document_id == document.id)
                    .order_by(DocumentPage.ordinal)
                ).all()
                text = "\n\n".join(p.text for p in pages)
                documents[document.filename] = DocumentText(
                    document.id,
                    document.filename,
                    text,
                    [
                        PageRange(p.char_start, p.char_start + len(p.text), p.page_number)
                        for p in pages
                    ],
                )
        evidence, labelled_pages = self._locate_evidence(dataset, documents)
        corpus = IndexedCorpus(
            setup, services, kb.id, documents, evidence, labelled_pages, chunk_count, indexing_ms
        )
        self._corpora[key] = corpus
        logger.info("evaluation.indexed", setup=setup.label(), chunks=chunk_count, ms=indexing_ms)
        return corpus

    @staticmethod
    def _locate_evidence(
        dataset: EvalDataset, documents: dict[str, DocumentText]
    ) -> tuple[dict[str, list[Span]], dict[str, set[tuple[str, int]]]]:
        problems: list[str] = []
        evidence: dict[str, list[Span]] = {}
        pages: dict[str, set[tuple[str, int]]] = {}
        for question in dataset.questions:
            spans: list[Span] = []
            labelled: set[tuple[str, int]] = set()
            for item in question.evidence:
                document = documents[item.document]
                span = locate(document, item.text)
                if span is None:
                    problems.append(
                        f"{question.id}: quote not found exactly once in {item.document}"
                    )
                    continue
                actual = document.pages_between(span.start, span.end)
                if (item.pages or []) != actual:
                    problems.append(
                        f"{question.id}: labelled pages {item.pages} but the quote is on {actual}"
                    )
                labelled |= {(document.document_id, page) for page in actual}
                spans.append(span)
            evidence[question.id] = spans
            pages[question.id] = labelled
        if problems:
            raise EvaluationError("The dataset does not match the corpus", details=problems)
        return evidence, pages

    # --- retrieval ------------------------------------------------------------------------------

    def run_retrieval(
        self, dataset: EvalDataset, variant: RetrievalVariant, ks: Sequence[int]
    ) -> tuple[IndexedCorpus, list[QuestionRetrieval]]:
        corpus = self.index(dataset, variant.index)
        service = corpus.services.retrieval_service
        results = []
        for question in dataset.questions:
            start = time.perf_counter()
            result = service.retrieve(
                [corpus.knowledge_base_id],
                question.question,
                top_k=max(ks),
                mode=variant.mode,
                rerank=variant.rerank,
            )
            latency = round((time.perf_counter() - start) * 1000, 2)
            ranking = [
                RankedChunk(
                    Span(hit.document.id, hit.chunk.char_start, hit.chunk.char_end),
                    tuple(
                        range(
                            hit.chunk.page_start, (hit.chunk.page_end or hit.chunk.page_start) + 1
                        )
                    )
                    if hit.chunk.page_start is not None
                    else (),
                )
                for hit in result.hits
            ]
            spans = corpus.evidence[question.id]
            metrics = (
                retrieval_metrics(
                    ranking, spans, ks, labelled_pages=corpus.labelled_pages[question.id]
                )
                if spans
                else {}
            )
            scores = [h.rerank_score for h in result.hits if h.rerank_score is not None]
            results.append(
                QuestionRetrieval(
                    question_id=question.id,
                    answerable=question.answerable,
                    tags=question.tags,
                    metrics=metrics,
                    top_rerank_score=max(scores) if scores else None,
                    latency_ms=latency,
                    question=question.question,
                    ranking=[
                        {
                            "rank": hit.rank,
                            "file": hit.document.filename,
                            "section": " > ".join(hit.chunk.section_path),
                            "pages": [hit.chunk.page_start, hit.chunk.page_end],
                            "relevant": is_relevant(item.span, spans),
                            "score": round(hit.score, 6),
                            "pre_rerank_rank": hit.pre_rerank_rank,
                        }
                        for hit, item in zip(result.hits, ranking, strict=True)
                    ],
                )
            )
        return corpus, results

    # --- answers --------------------------------------------------------------------------------

    def run_answers(
        self, dataset: EvalDataset, variant: AnswerVariant, questions: Sequence[EvalQuestion]
    ) -> tuple[IndexedCorpus, list[QuestionAnswer]]:
        corpus = self.index(dataset, variant.index)
        answers = corpus.services.answer_service
        config = answers.settings.model_copy(update=variant.generation)
        embedder = self._embedders[corpus.services.settings.embedding.model_name]
        out = []
        for i, question in enumerate(questions, start=1):
            self._progress(f"answers: {variant.name}", i - 1, len(questions))
            prepared = answers.prepare(
                corpus.knowledge_base_id,
                question.question,
                mode=variant.mode,
                rerank=variant.rerank,
                config=config,
            )
            result = answers.answer(prepared)
            spans = corpus.evidence[question.id]
            sources = result.sources
            cited = [s for s in sources if s.number in result.citations]

            answered = result.status == "answered"
            facts = key_fact_recall(question.key_facts, result.answer) if answered else 0.0
            relevance = None
            if answered:
                vectors = embedder.embed([question.question], kind="query")
                answer_vector = embedder.embed([result.answer], kind="passage")
                relevance = round(cosine(list(vectors[0]), list(answer_vector[0])), 4)
            completion = result.completion
            record: dict[str, Any] = {
                "question": question.question,
                "expected_answer": question.expected_answer,
                "answer": result.answer,
                "status": result.status,
                "refusal_reason": result.refusal_reason,
                "correct_refusal_decision": answered == question.answerable,
                "key_fact_recall": round(facts, 4) if question.answerable else None,
                "correct": (answered and facts == 1.0) if question.answerable else None,
                "citations": result.citations,
                "citation_precision": _precision(cited, spans),
                "citation_recall": _recall(cited, spans) if answered else None,
                "context_precision": _precision(sources, spans),
                "context_recall": _recall(sources, spans),
                "sources": len(sources),
                "grounding": result.grounding.status if result.grounding else None,
                "unsupported_numbers": result.grounding.unsupported_numbers
                if result.grounding
                else [],
                "uncited_sentences": result.grounding.uncited_sentences if result.grounding else [],
                "weakly_supported_sentences": result.grounding.weakly_supported_sentences
                if result.grounding
                else [],
                "verification": result.verification.verdict if result.verification else None,
                "unsupported_claims": result.verification.unsupported_claims
                if result.verification
                else [],
                "answer_relevance": relevance,
                "top_rerank_score": prepared.top_rerank_score,
                "prompt_tokens": completion.prompt_tokens if completion else None,
                "completion_tokens": completion.completion_tokens if completion else None,
                "timings_ms": result.timings_ms,
                "warnings": result.warnings,
            }
            out.append(QuestionAnswer(question.id, question.answerable, question.tags, record))
        self._progress(f"answers: {variant.name}", len(questions), len(questions))
        return corpus, out


def _span(source: Source) -> Span:
    return Span(source.hit.document.id, source.hit.chunk.char_start, source.hit.chunk.char_end)


def _recall(sources: Sequence[Source], evidence: Sequence[Span]) -> float | None:
    """Share of evidence quotes covered (>= 50%) by these sources."""
    if not evidence:
        return None
    covered = sum(
        any(coverage(_span(s), quote) >= COVERAGE_THRESHOLD for s in sources) for quote in evidence
    )
    return round(covered / len(evidence), 4)


def _precision(sources: Sequence[Source], evidence: Sequence[Span]) -> float | None:
    """Share of these sources that are relevant to the evidence."""
    if not evidence or not sources:
        return None
    return round(sum(is_relevant(_span(s), evidence) for s in sources) / len(sources), 4)


def select_questions(dataset: EvalDataset, ids: Sequence[str] | None) -> list[EvalQuestion]:
    if ids is None:
        return list(dataset.questions)
    known = {q.id: q for q in dataset.questions}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise EvaluationError(f"Unknown question ids: {unknown}")
    return [known[i] for i in ids]


__all__ = ["ExperimentConfig", "ExperimentRunner", "select_questions"]
