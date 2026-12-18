"""Evaluation building blocks: evidence matching, metric arithmetic, dataset and plan models."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from app.core.config import ChunkingConfig
from app.services.evaluation.config import IndexSetup, RetrievalPlan
from app.services.evaluation.dataset import EvalDataset, EvalQuestion
from app.services.evaluation.experiment import calibrate_threshold, summarise_retrieval
from app.services.evaluation.matching import (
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
    fact_present,
    key_fact_recall,
    retrieval_metrics,
)
from app.services.evaluation.report import render_report
from app.services.evaluation.runner import QuestionRetrieval
from app.utils.stats import describe, mean, percentile

TEXT = "Page one says Hello   World.\n\nPage two: the\nanswer is 42. Hello again."
DOC = DocumentText("d1", "a.pdf", TEXT, [PageRange(0, 28, 1), PageRange(30, len(TEXT), 2)])


class TestMatching:
    def test_locate_ignores_case_and_whitespace(self) -> None:
        span = locate(DOC, "the ANSWER is 42")
        assert span is not None
        assert TEXT[span.start : span.end] == "the\nanswer is 42"

    def test_locate_rejects_missing_and_ambiguous_quotes(self) -> None:
        assert locate(DOC, "not in the text") is None
        assert locate(DOC, "hello") is None  # occurs twice

    def test_pages_between(self) -> None:
        assert DOC.pages_between(0, 10) == [1]
        assert DOC.pages_between(20, 40) == [1, 2]
        unpaginated = DocumentText("d2", "a.md", "text", [PageRange(0, 4, None)])
        assert unpaginated.pages_between(0, 4) == []

    def test_coverage_and_relevance(self) -> None:
        quote = Span("d1", 100, 200)
        assert coverage(Span("d1", 150, 400), quote) == 0.5
        assert coverage(Span("d2", 100, 200), quote) == 0.0
        assert is_relevant(Span("d1", 150, 400), [quote])
        assert not is_relevant(Span("d1", 160, 400), [quote])
        # A chunk smaller than the quote is relevant when most of it lies inside the quote.
        assert not is_relevant(Span("d1", 191, 211), [quote])
        assert is_relevant(Span("d1", 185, 205), [quote])


class TestRetrievalMetrics:
    def test_hand_computed_example(self) -> None:
        q1, q2 = Span("d1", 0, 100), Span("d2", 0, 100)
        ranking = [
            RankedChunk(Span("d3", 0, 100), ()),  # irrelevant
            RankedChunk(Span("d1", 0, 120), (1,)),  # covers q1
            RankedChunk(Span("d2", 40, 200), ()),  # covers 60% of q2
        ]
        m = retrieval_metrics(ranking, [q1, q2], [1, 3], labelled_pages={("d1", 1), ("d1", 2)})
        assert m["mrr"] == 0.5
        assert m["precision@1"] == 0.0 and m["precision@3"] == pytest.approx(2 / 3)
        assert m["recall@1"] == 0.0 and m["recall@3"] == 1.0
        assert m["hit@1"] == 0.0 and m["hit@3"] == 1.0
        ideal = 1 + 1 / math.log2(3)
        assert m["ndcg@3"] == pytest.approx((1 / math.log2(3) + 1 / math.log2(4)) / ideal)
        assert m["ndcg@1"] == 0.0
        assert m["document_recall@3"] == 1.0 and m["document_recall@1"] == 0.0
        assert m["page_recall@3"] == 0.5

    def test_quote_is_credited_once_and_precision_divides_by_k(self) -> None:
        quote = Span("d1", 0, 100)
        ranking = [RankedChunk(Span("d1", 0, 100), ()), RankedChunk(Span("d1", 0, 90), ())]
        m = retrieval_metrics(ranking, [quote], [1, 5], labelled_pages=set())
        assert m["ndcg@5"] == 1.0  # the duplicate does not add gain
        assert m["precision@5"] == pytest.approx(2 / 5)
        assert "page_recall@5" not in m

    def test_empty_ranking(self) -> None:
        m = retrieval_metrics([], [Span("d1", 0, 10)], [3], labelled_pages=set())
        assert m["mrr"] == 0.0 and m["recall@3"] == 0.0 and m["ndcg@3"] == 0.0


class TestAnswerMetrics:
    @pytest.mark.parametrize(
        ("fact", "answer", "expected"),
        [
            ("8", "You get 8 days.", True),
            ("8", "You get 18 days.", False),
            ("8", "It is 8.5 percent.", False),
            ("8", "Up to 8, then more.", True),
            ("1200", "It costs 1,200 euros.", True),
            ("parental leave", "Paid Parental  Leave applies.", True),
            ("trains|rail", "Take the rail connection.", True),
            ("employee's", f"The employee{chr(0x2019)}s manager.", True),
            ("E-412", "Error e-412 means overload.", True),
        ],
    )
    def test_fact_present(self, fact: str, answer: str, expected: bool) -> None:
        assert fact_present(fact, answer) is expected

    def test_key_fact_recall(self) -> None:
        assert key_fact_recall(["27", "public holidays"], "27 days plus holidays") == 0.5
        assert key_fact_recall([], "anything") == 1.0

    def test_statistics(self) -> None:
        assert mean([]) is None and mean([1.0, 2.0]) == 1.5
        assert percentile([], 0.5) is None
        assert percentile([1, 2, 3, 4], 0.5) == 2.5
        assert percentile([5], 0.95) == 5
        assert describe([]) == {"count": 0, "mean": None, "p50": None, "p95": None, "max": None}
        assert describe([1.0, 3.0])["mean"] == 2.0
        assert cosine([1, 0], [0, 1]) == 0.0 and cosine([1, 1], [2, 2]) == pytest.approx(1.0)
        assert cosine([0, 0], [1, 1]) == 0.0


class TestModels:
    def test_answerable_question_needs_evidence(self) -> None:
        with pytest.raises(ValidationError, match="needs evidence"):
            EvalQuestion(id="q1", question="?", answerable=True)

    def test_unanswerable_question_has_no_facts(self) -> None:
        with pytest.raises(ValidationError, match="no evidence or facts"):
            EvalQuestion(id="q1", question="?", answerable=False, key_facts=["x"])

    def test_duplicate_ids(self) -> None:
        question = EvalQuestion(id="q1", question="?", answerable=False)
        with pytest.raises(ValidationError, match="duplicate"):
            EvalDataset(name="d", corpus="c", questions=[question, question])

    def test_plan_expands_the_matrix(self) -> None:
        plan = RetrievalPlan.model_validate(
            {
                "matrix": {
                    "chunking": [{"strategy": "fixed"}, {"strategy": "structure"}],
                    "mode": ["dense", "hybrid"],
                    "rerank": [False, True],
                }
            }
        )
        variants = plan.variants()
        assert len(variants) == 8
        assert len({v.index.key() for v in variants}) == 2
        assert variants[-1].label() == "structure/256+32, hybrid + rerank"

    def test_index_setup_label(self) -> None:
        setup = IndexSetup(
            chunking=ChunkingConfig(strategy="semantic", chunk_overlap=0),
            embedding_model="intfloat/e5-small-v2",
            contextual_headers=False,
        )
        assert setup.label() == "semantic/256 e5-small-v2 no-headers"


def _row(qid: str, answerable: bool, score: float | None, recall: float = 1.0) -> QuestionRetrieval:
    metrics = {"mrr": recall, "recall@5": recall} if answerable else {}
    return QuestionRetrieval(qid, answerable, ["fact"] if answerable else [], metrics, score, 10.0)


def test_summaries_and_calibration() -> None:
    rows = [
        _row("a", True, 0.9),
        _row("b", True, 0.004, recall=0.0),
        _row("u", False, 0.0001),
        _row("v", False, 0.8),
    ]
    summary = summarise_retrieval(rows, [5])
    assert summary["questions"] == 2
    assert summary["metrics"] == {"mrr": 0.5, "recall@5": 0.5}
    assert summary["by_tag"]["fact"]["n"] == 2
    table = {r["threshold"]: r for r in calibrate_threshold(rows)}
    assert table[0.001]["answerable_passed"] == 2 and table[0.001]["unanswerable_blocked"] == 1
    assert table[0.01]["answerable_passed"] == 1


def test_report_marks_llm_based_metrics() -> None:
    result = {
        "name": "x",
        "description": "",
        "dataset": {"name": "d", "description": "", "questions": 1, "answerable": 1},
        "started_at": "2026-01-01T00:00:00",
        "duration_s": 1.0,
        "environment": {
            "app_version": "0",
            "python": "3.11",
            "system": "Darwin",
            "machine": "x86_64",
            "cpu_count": 12,
        },
        "retrieval": [],
        "answers": [],
    }
    report = render_report(result)
    assert report.startswith("# Evaluation: x")
    assert "**LLM-based:**" in report and "self-assessment" in report
