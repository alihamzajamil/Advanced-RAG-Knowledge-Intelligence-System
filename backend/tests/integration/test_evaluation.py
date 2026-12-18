"""The evaluation engine end to end with model-free fakes: indexing a corpus, validating the
dataset against it, retrieval and answer metrics, the report, and the evaluation API."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.core.config import EvaluationSettings, Settings
from app.database.session import create_db_engine, create_session_factory
from app.models.evaluation import EvaluationRun
from app.services.evaluation.config import ExperimentConfig
from app.services.evaluation.dataset import load_dataset
from app.services.evaluation.experiment import run_experiment
from app.services.evaluation.report import render_report
from app.services.evaluation.runner import EvaluationError, ExperimentRunner
from app.services.evaluation.service import EvaluationService, InvalidExperimentError
from tests.fakes import (
    ExtractiveLLM,
    HashingEmbedder,
    OverlapReranker,
    create_test_app,
    make_test_chunker,
)

POLICY = """# Travel Policy

## Hotels

The hotel limit is 180 euros per night in Paris. Book through the travel portal.

## Trains

Journeys under four hours are taken by train, not by plane.
"""

PAGES = [
    "Annual Leave\n\nEvery employee receives 27 days of paid annual leave per year.",
    "Sick Leave\n\nTell your manager before 10:00 on the first day of illness.",
]

QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "q1",
        "question": "What is the hotel limit per night in Paris?",
        "expected_answer": "180 euros.",
        "answerable": True,
        "evidence": [
            {"document": "policy.md", "text": "The hotel limit is 180 euros per night in Paris."}
        ],
        "key_facts": ["180"],
        "tags": ["fact"],
    },
    {
        "id": "q2",
        "question": "How many days of paid annual leave does each employee receive?",
        "expected_answer": "27 days.",
        "answerable": True,
        "evidence": [
            {
                "document": "handbook.pdf",
                "pages": [1],
                "text": "Every employee receives 27 days of paid annual leave per year.",
            }
        ],
        "key_facts": ["27"],
        "tags": ["fact"],
    },
    {
        "id": "q3",
        "question": "When must I tell my manager about illness?",
        "expected_answer": "Before 10:00 on the first day.",
        "answerable": True,
        "evidence": [
            {
                "document": "handbook.pdf",
                "pages": [2],
                "text": "Tell your manager before 10:00 on the first day of illness.",
            }
        ],
        "key_facts": ["10:00"],
        "tags": ["paraphrase"],
    },
    {"id": "q4", "question": "Zebra quokka xylophone?", "answerable": False, "tags": ["off-topic"]},
]


def write_evaluation_dir(root: Path, questions: list[dict[str, Any]] | None = None) -> Path:
    corpus = root / "evaluation" / "corpus" / "mini"
    corpus.mkdir(parents=True)
    (corpus / "policy.md").write_text(POLICY)
    pdf = pymupdf.open()
    for text in PAGES:
        page = pdf.new_page()
        page.insert_textbox(pymupdf.Rect(56, 56, 540, 780), text, fontsize=11)
    pdf.save(corpus / "handbook.pdf")
    datasets = root / "evaluation" / "datasets"
    datasets.mkdir()
    dataset = {
        "name": "mini",
        "description": "test",
        "corpus": "evaluation/corpus/mini",
        "questions": questions or QUESTIONS,
    }
    (datasets / "mini.json").write_text(json.dumps(dataset))
    configs = root / "evaluation" / "configs"
    configs.mkdir()
    (configs / "quick.json").write_text(json.dumps(EXPERIMENT))
    return root / "evaluation"


# Small chunks (test tokens are words), so each document is split and ranking matters.
SMALL = {"strategy": "fixed", "chunk_size": 16, "chunk_overlap": 0, "min_chunk_size": 4}
EXPERIMENT: dict[str, Any] = {
    "name": "quick",
    "dataset": "evaluation/datasets/mini.json",
    "retrieval": {
        "k": [1, 3],
        "matrix": {"chunking": [SMALL], "mode": ["keyword", "hybrid"], "rerank": [False, True]},
    },
    "answers": {
        "variants": [
            {"name": "default", "index": {"chunking": SMALL}, "generation": {"verify": True}}
        ]
    },
}


def make_runner(settings: Settings, root: Path) -> ExperimentRunner:
    embedder = HashingEmbedder()
    return ExperimentRunner(
        settings,
        repo_root=root,
        work_dir=root / "work",
        embedder_factory=lambda _settings: embedder,
        chunker_factory=lambda _settings, _embedder: make_test_chunker(embedder),
        reranker=OverlapReranker(),
        llm=ExtractiveLLM(),
    )


def test_experiment_end_to_end(settings: Settings, tmp_path: Path) -> None:
    write_evaluation_dir(tmp_path)
    dataset = load_dataset(tmp_path / "evaluation/datasets/mini.json")
    runner = make_runner(settings, tmp_path)
    try:
        result = run_experiment(ExperimentConfig.model_validate(EXPERIMENT), dataset, runner)
    finally:
        runner.close()

    assert len(result["retrieval"]) == 4
    for entry in result["retrieval"]:
        assert entry["chunks"] >= 3
        assert entry["summary"]["questions"] == 3
        # Every quote is short and distinctive: each variant finds all of them in the top 3.
        assert entry["summary"]["metrics"]["recall@3"] == 1.0
        assert entry["summary"]["metrics"]["page_recall@3"] == 1.0
        questions = {q.id: q.question for q in dataset.questions}
        assert all(q["question"] == questions[q["question_id"]] for q in entry["questions"])
    reranked = [e for e in result["retrieval"] if e["variant"]["rerank"]]
    assert all("threshold_calibration" in e for e in reranked)
    assert all("threshold_calibration" not in e for e in result["retrieval"] if e not in reranked)

    (answers,) = result["answers"]
    summary = answers["summary"]
    assert summary["answerable"]["n"] == 3
    assert summary["unanswerable"] == {
        "n": 1,
        "refused": 1,
        "refusal_reasons": {"insufficient_evidence": 1},
    }
    rows = {q["id"]: q for q in answers["questions"]}
    assert rows["q1"]["correct"] is True and rows["q1"]["citation_precision"] == 1.0
    assert rows["q1"]["verification"] == "supported"
    assert rows["q1"]["answer_relevance"] is not None
    assert rows["q4"]["correct"] is None and rows["q4"]["correct_refusal_decision"] is True
    assert summary["refusal_decision_accuracy"] == 1.0

    report = render_report(result)
    assert "## Retrieval" in report and "## Answers" in report
    assert "keyword + rerank" in report and "Evidence-gate calibration" in report


def test_mislabelled_page_fails_loudly(settings: Settings, tmp_path: Path) -> None:
    questions = json.loads(json.dumps(QUESTIONS))
    questions[1]["evidence"][0]["pages"] = [2]
    questions[2]["evidence"][0]["text"] = "This sentence is not in the handbook."
    write_evaluation_dir(tmp_path, questions)
    dataset = load_dataset(tmp_path / "evaluation/datasets/mini.json")
    config = ExperimentConfig.model_validate({**EXPERIMENT, "answers": None})
    runner = make_runner(settings, tmp_path)
    try:
        with pytest.raises(EvaluationError) as raised:
            run_experiment(config, dataset, runner)
    finally:
        runner.close()
    assert raised.value.details == [
        "q2: labelled pages [2] but the quote is on [1]",
        "q3: quote not found exactly once in handbook.pdf",
    ]


def test_missing_corpus_file(settings: Settings, tmp_path: Path) -> None:
    questions = json.loads(json.dumps(QUESTIONS))
    questions[0]["evidence"][0]["document"] = "missing.md"
    write_evaluation_dir(tmp_path, questions)
    dataset = load_dataset(tmp_path / "evaluation/datasets/mini.json")
    runner = make_runner(settings, tmp_path)
    try:
        with pytest.raises(EvaluationError, match="not in the corpus"):
            run_experiment(ExperimentConfig.model_validate(EXPERIMENT), dataset, runner)
    finally:
        runner.close()


# --- API -----------------------------------------------------------------------------------------


@pytest.fixture
def eval_settings(settings: Settings, tmp_path: Path) -> Settings:
    root = write_evaluation_dir(tmp_path / "repo")
    return settings.model_copy(update={"evaluation": EvaluationSettings(dir=root)})


@pytest.fixture
def eval_client(eval_settings: Settings) -> Any:
    with TestClient(create_test_app(eval_settings)) as client:
        yield client


def wait_for(client: TestClient, run_id: str, timeout_s: float = 60) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        body: dict[str, Any] = client.get(f"/api/v1/evaluations/{run_id}").json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise AssertionError("evaluation did not finish")


def test_api_runs_a_preset(eval_client: TestClient, eval_settings: Settings) -> None:
    datasets = eval_client.get("/api/v1/evaluation/datasets").json()
    assert datasets == [
        {
            "file": "evaluation/datasets/mini.json",
            "name": "mini",
            "description": "test",
            "questions": 4,
            "answerable": 3,
            "documents": ["handbook.pdf", "policy.md"],
        }
    ]
    presets = eval_client.get("/api/v1/evaluation/presets").json()
    assert [p["file"] for p in presets] == ["evaluation/configs/quick.json"]

    created = eval_client.post("/api/v1/evaluations", json={"preset": "quick.json"})
    assert created.status_code == 202
    run_id = created.json()["id"]
    assert created.json()["status"] == "queued"

    body = wait_for(eval_client, run_id)
    assert body["status"] == "completed", body["error"]
    assert body["result"]["answers"][0]["summary"]["answerable"]["accuracy"] == 1.0
    assert body["progress"]["stage"] == "answers: default"
    listed = eval_client.get("/api/v1/evaluations").json()["items"]
    assert [r["id"] for r in listed] == [run_id]

    report = eval_client.get(f"/api/v1/evaluations/{run_id}/report")
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/markdown")
    assert report.text.startswith("# Evaluation: quick")
    # The isolated environment is removed afterwards.
    assert not (eval_settings.evaluation_work_dir / run_id).exists()

    assert eval_client.delete(f"/api/v1/evaluations/{run_id}").status_code == 204
    missing = eval_client.get(f"/api/v1/evaluations/{run_id}")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"


def test_api_reports_failed_runs(eval_client: TestClient, eval_settings: Settings) -> None:
    questions = json.loads(json.dumps(QUESTIONS))
    questions[1]["evidence"][0]["pages"] = [2]
    bad = {"name": "bad", "corpus": "evaluation/corpus/mini", "questions": questions}
    (eval_settings.evaluation.dir / "datasets" / "bad.json").write_text(json.dumps(bad))
    config = {**EXPERIMENT, "name": "bad", "dataset": "evaluation/datasets/bad.json"}
    run = eval_client.post("/api/v1/evaluations", json={"config": config}).json()

    body = wait_for(eval_client, run["id"])
    assert body["status"] == "failed"
    assert "labelled pages [2] but the quote is on [1]" in body["error"]
    report = eval_client.get(f"/api/v1/evaluations/{run['id']}/report")
    assert report.status_code == 409 and report.json()["error"]["code"] == "conflict"


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({}, 422, "validation_error"),
        ({"preset": "quick.json", "config": EXPERIMENT}, 422, "validation_error"),
        ({"preset": "nope.json"}, 404, "not_found"),
        ({"config": {**EXPERIMENT, "dataset": "../../etc/x.json"}}, 422, "invalid_experiment"),
        (
            {"config": {**EXPERIMENT, "dataset": "evaluation/datasets/no.json"}},
            422,
            "invalid_experiment",
        ),
        (
            {
                "config": {
                    **EXPERIMENT,
                    "answers": {"questions": ["q9"], "variants": [{"name": "x"}]},
                }
            },
            422,
            "invalid_experiment",
        ),
        (
            {"config": {"name": "empty", "dataset": "evaluation/datasets/mini.json"}},
            422,
            "invalid_experiment",
        ),
    ],
)
def test_api_rejects_invalid_requests(
    eval_client: TestClient, body: dict[str, Any], status: int, code: str
) -> None:
    response = eval_client.post("/api/v1/evaluations", json=body)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


# --- service lifecycle (worker thread not started) ------------------------------------------------


@pytest.fixture
def service(eval_settings: Settings) -> EvaluationService:
    engine = create_db_engine(eval_settings.database_url)
    embedder = HashingEmbedder()
    return EvaluationService(
        create_session_factory(engine),
        eval_settings,
        embedder=lambda: embedder,
        reranker=OverlapReranker,
        llm=ExtractiveLLM(),
        chunker=make_test_chunker(embedder),
    )


def test_cancel_and_delete(service: EvaluationService) -> None:
    config = ExperimentConfig.model_validate(EXPERIMENT)
    run = service.create(config)
    assert service.get(run.id).status == "queued"
    assert service.cancel(run.id).status == "cancelled"
    with pytest.raises(Exception, match="already cancelled"):
        service.cancel(run.id)
    service.run_pending()  # nothing queued: the cancelled run is not executed
    assert service.get(run.id).result is None
    service.delete(run.id)
    with pytest.raises(Exception, match="not found"):
        service.get(run.id)


def test_restart_marks_interrupted_runs_failed(service: EvaluationService) -> None:
    run = service.create(ExperimentConfig.model_validate(EXPERIMENT))
    with service._sessions.begin() as session:  # simulate a crash mid-run
        stored = session.get(EvaluationRun, run.id)
        assert stored is not None
        stored.status = "running"
    service.start()
    service.stop()
    after = service.get(run.id)
    assert after.status == "failed" and after.error == "Interrupted by a server restart"


def test_running_run_can_be_cancelled(service: EvaluationService) -> None:
    run = service.create(ExperimentConfig.model_validate(EXPERIMENT))
    original = service._set

    def cancel_once_running(run_id: str, **values: Any) -> None:
        original(run_id, **values)
        if "progress" in values:
            service.cancel(run_id)

    service._set = cancel_once_running  # type: ignore[method-assign]
    service.run_pending()
    assert service.get(run.id).status == "cancelled"
    with pytest.raises(Exception, match="already cancelled"):
        service.cancel(run.id)


def test_invalid_dataset_file(service: EvaluationService) -> None:
    (service.root / "datasets" / "broken.json").write_text("{not json")
    config = ExperimentConfig.model_validate(
        {**EXPERIMENT, "dataset": "evaluation/datasets/broken.json"}
    )
    with pytest.raises(InvalidExperimentError, match="Invalid dataset"):
        service.create(config)
