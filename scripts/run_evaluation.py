"""Run an evaluation experiment and write its comparison report.

    cd backend && uv run python ../scripts/run_evaluation.py ../evaluation/configs/retrieval.json

Writes evaluation/reports/<experiment name>/report.md and results.json. Answer experiments need
llama-server running (scripts/run_llama_server.sh).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.core.logging import configure_logging  # noqa: E402
from app.services.evaluation.config import RetrievalVariant, load_experiment  # noqa: E402
from app.services.evaluation.dataset import load_dataset  # noqa: E402
from app.services.evaluation.experiment import calibrate_threshold, run_experiment  # noqa: E402
from app.services.evaluation.report import render_report  # noqa: E402
from app.services.evaluation.runner import (  # noqa: E402
    EvaluationError,
    ExperimentRunner,
    QuestionRetrieval,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("config", type=Path, help="Experiment configuration (JSON).")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "evaluation" / "reports")
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="Re-render report.md from the experiment's existing results.json.",
    )
    args = parser.parse_args()

    settings = get_settings()
    configure_logging("WARNING", json_logs=False)
    config = load_experiment(args.config)
    target = args.out / config.name
    if args.render_only:
        result = json.loads((target / "results.json").read_text())
        for entry in result.get("retrieval", []):  # labels are derived, so re-derive them
            entry["label"] = RetrievalVariant.model_validate(entry["variant"]).label()
            if "threshold_calibration" in entry:
                rows = [QuestionRetrieval(**q) for q in entry["questions"]]
                entry["threshold_calibration"] = calibrate_threshold(rows)
        (target / "report.md").write_text(render_report(result))
        print(f"report: {target / 'report.md'}")
        return 0
    dataset = load_dataset(REPO_ROOT / config.dataset)

    def progress(stage: str, done: int, total: int) -> None:
        print(f"\r{stage}: {done}/{total}", end="\n" if done == total else "", flush=True)

    with tempfile.TemporaryDirectory(prefix="rag-eval-") as work:
        runner = ExperimentRunner(
            settings, repo_root=REPO_ROOT, work_dir=Path(work), progress=progress
        )
        try:
            result = run_experiment(config, dataset, runner)
        except EvaluationError as exc:
            print(f"error: {exc.message}", file=sys.stderr)
            for detail in exc.details or []:
                print(f"  - {detail}", file=sys.stderr)
            return 1
        finally:
            runner.close()

    target.mkdir(parents=True, exist_ok=True)
    (target / "results.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    (target / "report.md").write_text(render_report(result))
    print(f"report: {target / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
