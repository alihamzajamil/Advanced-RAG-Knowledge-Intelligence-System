"""Experiment orchestration and aggregation: per-question results → comparison tables."""

from __future__ import annotations

import platform
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from app import __version__
from app.services.evaluation.config import ExperimentConfig
from app.services.evaluation.dataset import EvalDataset
from app.services.evaluation.runner import (
    ExperimentRunner,
    QuestionAnswer,
    QuestionRetrieval,
    select_questions,
)
from app.utils.stats import mean, percentile

CALIBRATION_THRESHOLDS = (0.0, 0.001, 0.003, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2)


def summarise_retrieval(results: Sequence[QuestionRetrieval], ks: Sequence[int]) -> dict[str, Any]:
    answerable = [r for r in results if r.answerable and r.metrics]
    keys = list(dict.fromkeys(key for r in answerable for key in r.metrics))
    # Page recall exists only for questions with evidence in paginated documents.
    summary = {key: mean([r.metrics[key] for r in answerable if key in r.metrics]) for key in keys}
    latencies = [r.latency_ms for r in results]
    focus = 5 if 5 in ks else max(ks)
    tags: dict[str, list[QuestionRetrieval]] = defaultdict(list)
    for r in answerable:
        for tag in r.tags:
            tags[tag].append(r)
    return {
        "questions": len(answerable),
        "metrics": summary,
        "latency_ms": {"p50": percentile(latencies, 0.5), "p95": percentile(latencies, 0.95)},
        "by_tag": {
            tag: {
                "n": len(items),
                f"recall@{focus}": mean([r.metrics[f"recall@{focus}"] for r in items]),
                "mrr": mean([r.metrics["mrr"] for r in items]),
            }
            for tag, items in sorted(tags.items())
        },
    }


def calibrate_threshold(results: Sequence[QuestionRetrieval]) -> list[dict[str, Any]]:
    """How the evidence gate (best rerank score ≥ threshold) would treat each question:
    answerable questions should pass, unanswerable ones should be blocked."""
    answerable = [r.top_rerank_score or 0.0 for r in results if r.answerable]
    unanswerable = [r.top_rerank_score or 0.0 for r in results if not r.answerable]
    rows = []
    for threshold in CALIBRATION_THRESHOLDS:
        rows.append(
            {
                "threshold": threshold,
                "answerable_passed": sum(s >= threshold for s in answerable),
                "answerable_total": len(answerable),
                "unanswerable_blocked": sum(s < threshold for s in unanswerable),
                "unanswerable_total": len(unanswerable),
            }
        )
    return rows


def summarise_answers(results: Sequence[QuestionAnswer]) -> dict[str, Any]:
    answerable = [r.record for r in results if r.answerable]
    unanswerable = [r.record for r in results if not r.answerable]
    answered = [r for r in answerable if r["status"] == "answered"]

    def avg(rows: Sequence[dict[str, Any]], key: str) -> float | None:
        return mean([r[key] for r in rows if r.get(key) is not None])

    all_rows = [r.record for r in results]
    agreement: dict[str, Counter[str]] = defaultdict(Counter)
    for row in answered:
        agreement[str(row["grounding"])]["correct" if row["correct"] else "incorrect"] += 1
    verification: dict[str, Counter[str]] = defaultdict(Counter)
    for row in answered:
        if row["verification"] is not None:
            verification[row["verification"]]["correct" if row["correct"] else "incorrect"] += 1
    return {
        "answerable": {
            "n": len(answerable),
            "answered": len(answered),
            "accuracy": mean([1.0 if r["correct"] else 0.0 for r in answerable]),
            "key_fact_recall": avg(answerable, "key_fact_recall"),
            "citation_precision": avg(answered, "citation_precision"),
            "citation_recall": avg(answered, "citation_recall"),
            "context_precision": avg(answerable, "context_precision"),
            "context_recall": avg(answerable, "context_recall"),
            "answer_relevance": avg(answered, "answer_relevance"),
            "false_refusals": len(answerable) - len(answered),
        },
        "unanswerable": {
            "n": len(unanswerable),
            "refused": sum(r["status"] == "refused" for r in unanswerable),
            "refusal_reasons": dict(Counter(str(r["refusal_reason"]) for r in unanswerable)),
        },
        "refusal_decision_accuracy": mean(
            [1.0 if r["correct_refusal_decision"] else 0.0 for r in all_rows]
        ),
        "grounding_vs_correctness": {k: dict(v) for k, v in sorted(agreement.items())},
        "verification_vs_correctness": {k: dict(v) for k, v in sorted(verification.items())},
        "latency_ms": {
            "total_p50": percentile([r["timings_ms"].get("total", 0) for r in all_rows], 0.5),
            "total_p95": percentile([r["timings_ms"].get("total", 0) for r in all_rows], 0.95),
            "first_token_p50": percentile(
                [
                    r["timings_ms"]["time_to_first_token"]
                    for r in all_rows
                    if "time_to_first_token" in r["timings_ms"]
                ],
                0.5,
            ),
        },
        "prompt_tokens_mean": avg(all_rows, "prompt_tokens"),
    }


def run_experiment(
    config: ExperimentConfig, dataset: EvalDataset, runner: ExperimentRunner
) -> dict[str, Any]:
    started = datetime.now(UTC)
    clock = time.perf_counter()
    result: dict[str, Any] = {
        "name": config.name,
        "description": config.description,
        "dataset": {
            "name": dataset.name,
            "description": dataset.description,
            "questions": len(dataset.questions),
            "answerable": sum(q.answerable for q in dataset.questions),
        },
        "started_at": started.isoformat(timespec="seconds"),
        "environment": {
            "app_version": __version__,
            "python": platform.python_version(),
            "machine": platform.machine(),
            "system": platform.system(),
            "cpu_count": __import__("os").cpu_count(),
        },
        "retrieval": [],
        "answers": [],
    }
    if config.retrieval is not None:
        plan = config.retrieval
        variants = plan.variants()
        for i, variant in enumerate(variants):
            runner.report_progress("retrieval", i, len(variants))
            corpus, rows = runner.run_retrieval(dataset, variant, plan.k)
            services = corpus.services
            entry = {
                "label": variant.label(),
                "variant": variant.model_dump(mode="json"),
                "embedding_model": services.settings.embedding.model_name,
                "reranker_model": services.settings.retrieval.reranker_model
                if variant.rerank
                else None,
                "chunks": corpus.chunk_count,
                "indexing_ms": corpus.indexing_ms,
                "summary": summarise_retrieval(rows, plan.k),
                "questions": [r.__dict__ for r in rows],
            }
            if variant.rerank:
                entry["threshold_calibration"] = calibrate_threshold(rows)
            result["retrieval"].append(entry)
        runner.report_progress("retrieval", len(variants), len(variants))
    if config.answers is not None:
        questions = select_questions(dataset, config.answers.questions)
        for answer_variant in config.answers.variants:
            answer_corpus, answer_rows = runner.run_answers(dataset, answer_variant, questions)
            env = answer_corpus.services
            generation = env.answer_service.settings.model_copy(update=answer_variant.generation)
            result["answers"].append(
                {
                    "name": answer_variant.name,
                    "variant": answer_variant.model_dump(mode="json"),
                    "index": answer_variant.index.label(),
                    "llm_model": env.llm.model_name,
                    "generation": generation.model_dump(mode="json"),
                    "summary": summarise_answers(answer_rows),
                    "questions": [
                        {"id": r.question_id, "tags": r.tags, **r.record} for r in answer_rows
                    ],
                }
            )
    result["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    result["duration_s"] = round(time.perf_counter() - clock, 1)
    return result
