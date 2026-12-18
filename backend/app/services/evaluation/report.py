"""Markdown comparison report from an experiment result."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

MISSING = "n/a"


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return MISSING
    if isinstance(value, float):
        return f"{value:.0f}" if abs(value) >= 100 else f"{value:.{digits}f}"
    return str(value)


def _seconds(ms: float | None) -> str:
    return MISSING if ms is None else f"{ms / 1000:.1f}"


def _cell(value: Any) -> str:
    return _fmt(value).replace("|", "\\|").replace("\n", " ")


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return lines


def render_report(result: dict[str, Any]) -> str:
    ds = result["dataset"]
    env = result["environment"]
    out = [
        f"# Evaluation: {result['name']}",
        "",
        result.get("description") or "",
        "",
        f"- Dataset: **{ds['name']}**, {ds['questions']} questions ({ds['answerable']} "
        f"answerable). {ds['description']}",
        f"- Run: {result['started_at']} UTC, {result['duration_s']} s, app {env['app_version']}, "
        f"Python {env['python']}, {env['system']} {env['machine']}, "
        f"{env['cpu_count']} logical CPUs",
        f"- One answerable question is {100 / max(ds['answerable'], 1):.1f} percentage points of a "
        "recall or accuracy figure: treat small differences as noise.",
        "",
    ]
    retrieval = result.get("retrieval") or []
    if retrieval:
        out += _retrieval(retrieval)
    answers = result.get("answers") or []
    if answers:
        out += _answers(answers)
    out += [
        "## Method",
        "",
        "All retrieval metrics and every answer metric except *verification* are deterministic.",
        "",
        "- Evidence is labelled as verbatim quotes. A chunk *covers* a quote when it contains at "
        "least half of it, and is *relevant* when it overlaps a quote by at least half of the "
        "shorter of the two. Quotes are located in the indexed text, and their page labels are "
        "checked before anything is measured.",
        "- precision@k: relevant chunks in the top k ÷ k. recall@k: quotes covered in the top k "
        "÷ quotes. MRR: 1 / rank of the first relevant chunk. nDCG@k: each quote credited once, "
        "at the first rank covering it. Page recall@k: labelled (document, page) pairs among the "
        "top-k chunks (PDF evidence only).",
        "- Accuracy: answered, and every key fact present (numbers matched as whole numbers, "
        "alternatives accepted). Citation precision/recall: cited sources that are relevant / "
        "quotes covered by cited sources. Context precision/recall: the same for every source "
        "given to the model. Answer relevance: cosine similarity between the question's and the "
        "answer's embeddings (a proxy; it says nothing about correctness).",
        "- **LLM-based:** *verification* is the generating model (the same 4B model) checking its "
        "own answer against the sources. It is a self-assessment, not an independent judge; the "
        "tables show how often it agrees with the deterministic correctness labels.",
        "- Limitations: a small, self-authored corpus and dataset (questions written by the same "
        "person who wrote the documents tend to reuse their vocabulary, which favours keyword "
        "search). Key-fact matching can miss a correct paraphrase (e.g. 'a quarter' for '25%').",
        "",
    ]
    return "\n".join(out)


def _retrieval(entries: list[dict[str, Any]]) -> list[str]:
    ks = sorted(
        {int(key.split("@")[1]) for e in entries for key in e["summary"]["metrics"] if "@" in key}
    )
    focus = 5 if 5 in ks else ks[-1]
    rows = []
    for e in entries:
        m = e["summary"]["metrics"]
        rows.append(
            [
                e["label"],
                e["chunks"],
                m.get("precision@1"),
                m.get("recall@1"),
                m.get(f"recall@{focus}"),
                m.get(f"recall@{ks[-1]}"),
                m.get("mrr"),
                m.get(f"ndcg@{focus}"),
                m.get(f"page_recall@{focus}"),
                e["summary"]["latency_ms"]["p50"],
                e["summary"]["latency_ms"]["p95"],
            ]
        )
    out = [
        "## Retrieval",
        "",
        *_table(
            [
                "Variant",
                "Chunks",
                "P@1",
                "R@1",
                f"R@{focus}",
                f"R@{ks[-1]}",
                "MRR",
                f"nDCG@{focus}",
                f"Page R@{focus}",
                "p50 ms",
                "p95 ms",
            ],
            rows,
        ),
        "",
        f"### Recall@{focus} by question type",
        "",
    ]
    tags = sorted({tag for e in entries for tag in e["summary"]["by_tag"]})
    out += _table(
        [
            "Variant",
            *[f"{t} (n={entries[0]['summary']['by_tag'].get(t, {}).get('n', 0)})" for t in tags],
        ],
        [
            [e["label"], *[e["summary"]["by_tag"].get(t, {}).get(f"recall@{focus}") for t in tags]]
            for e in entries
        ],
    )
    out += ["", "### Questions whose evidence is not at rank 1", ""]
    for e in entries:
        misses = [
            f"{q['question_id']} (MRR {q['metrics']['mrr']:.2f})"
            for q in e["questions"]
            if q["answerable"] and q["metrics"].get("precision@1", 0) < 1
        ]
        out.append(f"- {e['label']}: {', '.join(misses) or 'none'}")
    calibrated = [e for e in entries if e.get("threshold_calibration")]
    if calibrated:
        # Calibrate on the production default (hybrid + rerank) when the run includes it.
        e = next((c for c in calibrated if c["variant"]["mode"] == "hybrid"), calibrated[0])
        out += [
            "",
            f"### Evidence-gate calibration ({e['label']})",
            "",
            "The answer pipeline refuses without calling the LLM when the best rerank score is "
            "below a threshold. Each row shows how that threshold would treat this dataset.",
            "",
        ]
        out += _table(
            ["Threshold", "Answerable passed", "Unanswerable blocked"],
            [
                [
                    r["threshold"],
                    f"{r['answerable_passed']}/{r['answerable_total']}",
                    f"{r['unanswerable_blocked']}/{r['unanswerable_total']}",
                ]
                for r in e["threshold_calibration"]
            ],
        )
        scores = sorted(
            ((q["top_rerank_score"] or 0.0), q["question_id"], q["answerable"])
            for q in e["questions"]
        )
        low_answerable = [f"{qid} {s:.4f}" for s, qid, a in scores if a][:3]
        high_unanswerable = [f"{qid} {s:.4f}" for s, qid, a in reversed(scores) if not a][:4]
        out += [
            "",
            f"Lowest-scoring answerable questions: {', '.join(low_answerable)}. Highest-scoring "
            f"unanswerable questions: {', '.join(high_unanswerable)}.",
        ]
    return [*out, ""]


def _answers(entries: list[dict[str, Any]]) -> list[str]:
    rows = []
    for e in entries:
        a = e["summary"]["answerable"]
        u = e["summary"]["unanswerable"]
        latency = e["summary"]["latency_ms"]
        rows.append(
            [
                e["name"],
                a["accuracy"],
                a["key_fact_recall"],
                f"{a['false_refusals']}/{a['n']}",
                f"{u['refused']}/{u['n']}",
                a["citation_precision"],
                a["citation_recall"],
                a["context_precision"],
                a["context_recall"],
                a["answer_relevance"],
                _seconds(latency["first_token_p50"]),
                _seconds(latency["total_p50"]),
                e["summary"]["prompt_tokens_mean"],
            ]
        )
    out = [
        "## Answers",
        "",
        *_table(
            [
                "Variant",
                "Accuracy",
                "Key facts",
                "False refusals",
                "Unanswerable refused",
                "Citation P",
                "Citation R",
                "Context P",
                "Context R",
                "Answer relevance",
                "First token p50 s",
                "Total p50 s",
                "Prompt tokens",
            ],
            rows,
        ),
        "",
    ]
    for e in entries:
        s = e["summary"]
        out += [
            f"### {e['name']}",
            "",
            f"Model {e['llm_model']}; index {e['index']}; context budget "
            f"{e['generation']['context_tokens']} tokens, max {e['generation']['max_sources']} "
            f"sources, temperature {e['generation']['temperature']}, evidence threshold "
            f"{e['generation']['min_rerank_score']}.",
            "",
            f"- Unanswerable questions, refusal reasons: {s['unanswerable']['refusal_reasons']}",
            "- Grounding check vs correctness (answered questions): "
            f"{s['grounding_vs_correctness']}",
        ]
        if s["verification_vs_correctness"]:
            out.append(
                f"- Verification (LLM-based) vs correctness: {s['verification_vs_correctness']}"
            )
        wrong = [
            q for q in e["questions"] if q["correct"] is False or not q["correct_refusal_decision"]
        ]
        if wrong:
            out += ["", "| Question | Expected | Answer | Status |", "|---|---|---|---|"]
            for q in wrong:
                answer = " ".join(q["answer"].split())
                out.append(
                    f"| {q['id']}: {q['question']} | {q['expected_answer'] or '(refuse)'} | "
                    f"{answer[:220]} | {q['status']}"
                    f"{' (' + q['refusal_reason'] + ')' if q['refusal_reason'] else ''} |"
                )
        out.append("")
    return out
