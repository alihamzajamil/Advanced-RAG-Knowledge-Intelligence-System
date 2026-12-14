"""Verify the local ML stack and measure baseline speeds on this machine.

Checks, in order (each section can be skipped):

1. System and Python environment (CPU, cores, RAM, AVX2, library versions).
2. Embedding model throughput (Sentence-Transformers, from models/hf/).
3. Reranker latency (cross-encoder, from models/hf/).
4. llama-server prompt-processing and generation speed (uses its built-in ``timings``).

Nothing is downloaded: models must already exist locally (see scripts/download_models.py).
Results are printed and written as JSON to ``evaluation/benchmarks/environment.local.json``.

    cd backend
    uv run --extra ml python ../scripts/check_environment.py
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
HF_DIR = REPO_ROOT / "models" / "hf"
OUTPUT = REPO_ROOT / "evaluation" / "benchmarks" / "environment.local.json"

# Deterministic synthetic passage (~180 tokens) so runs are comparable across machines.
_SENTENCES = [
    "The quarterly report shows revenue growth across all regional business units.",
    "Operating expenses increased because of new hiring in engineering and support.",
    "Management expects margins to stabilise once the migration project completes.",
    "Customer retention improved after the onboarding process was redesigned.",
    "The audit committee reviewed internal controls and found no material weaknesses.",
    "Capital expenditure focused on data-centre capacity and network upgrades.",
]
PASSAGE = " ".join(_SENTENCES * 2)


def _sysctl(name: str) -> str | None:
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux kilobytes.
    return round(peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024, 1)


def system_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count(),
    }
    if sys.platform == "darwin":
        info["cpu"] = _sysctl("machdep.cpu.brand_string")
        info["physical_cpus"] = int(_sysctl("hw.physicalcpu") or 0)
        info["ram_gb"] = round(int(_sysctl("hw.memsize") or 0) / 1024**3, 1)
        features = f"{_sysctl('machdep.cpu.features')} {_sysctl('machdep.cpu.leaf7_features')}"
        info["avx2"] = "AVX2" in features
        info["avx512"] = "AVX512F" in features
    for module in ("numpy", "torch", "transformers", "sentence_transformers"):
        try:
            info[f"{module}_version"] = __import__(module).__version__
        except ImportError as exc:
            info[f"{module}_version"] = f"NOT INSTALLED ({exc})"
    try:
        import torch

        info["torch_threads"] = torch.get_num_threads()
        info["torch_mkl"] = torch.backends.mkl.is_available()
    except ImportError:
        pass
    return info


def _local_model(repo_id: str) -> Path:
    path = HF_DIR / repo_id.replace("/", "--")
    if not path.is_dir():
        raise FileNotFoundError(f"{path} missing; download it with scripts/download_models.py")
    return path


def bench_embeddings(repo_id: str, passages: int, batch_size: int) -> dict[str, Any]:
    from sentence_transformers import SentenceTransformer

    start = time.perf_counter()
    model = SentenceTransformer(str(_local_model(repo_id)), device="cpu")
    load_s = time.perf_counter() - start

    texts = [f"{i}. {PASSAGE}" for i in range(passages)]
    model.encode(texts[:batch_size], batch_size=batch_size)  # warm-up
    start = time.perf_counter()
    vectors = model.encode(texts, batch_size=batch_size, normalize_embeddings=True)
    elapsed = time.perf_counter() - start
    tokens = len(model.tokenizer(PASSAGE)["input_ids"])
    return {
        "model": repo_id,
        "load_s": round(load_s, 2),
        "dimension": int(vectors.shape[1]),
        "passage_tokens": tokens,
        "passages": passages,
        "batch_size": batch_size,
        "passages_per_s": round(passages / elapsed, 1),
        "unit_norm": bool(abs(float((vectors[0] ** 2).sum()) - 1.0) < 1e-4),
        "peak_rss_mb": _peak_rss_mb(),
    }


def bench_reranker(repo_id: str, candidates: int, repeats: int) -> dict[str, Any]:
    from sentence_transformers import CrossEncoder

    start = time.perf_counter()
    model = CrossEncoder(str(_local_model(repo_id)), device="cpu")
    load_s = time.perf_counter() - start

    query = "Why did operating expenses increase?"
    pairs = [(query, f"{i}. {PASSAGE}") for i in range(candidates)]
    model.predict(pairs)  # warm-up
    timings = []
    for _ in range(repeats):
        start = time.perf_counter()
        model.predict(pairs)
        timings.append(time.perf_counter() - start)
    return {
        "model": repo_id,
        "load_s": round(load_s, 2),
        "candidates": candidates,
        "median_latency_ms": round(statistics.median(timings) * 1000, 1),
        "peak_rss_mb": _peak_rss_mb(),
    }


def bench_llm(base_url: str, prompt_repeats: int, n_predict: int, runs: int) -> dict[str, Any]:
    import httpx

    with httpx.Client(base_url=base_url, timeout=600) as client:
        client.get("/health").raise_for_status()
        props = client.get("/props").json()
        prompt = (
            "Summarise the following notes in three sentences.\n\n"
            + "\n".join([PASSAGE] * prompt_repeats)
            + "\n\nSummary:"
        )
        results = []
        for _ in range(runs):
            response = client.post(
                "/completion",
                json={
                    "prompt": prompt,
                    "n_predict": n_predict,
                    "temperature": 0,
                    "cache_prompt": False,  # measure full prefill every run
                },
            )
            response.raise_for_status()
            results.append(response.json()["timings"])

    def median(key: str) -> float:
        return round(statistics.median(float(r[key]) for r in results), 2)

    return {
        "base_url": base_url,
        # File name only: absolute paths would leak local usernames into committed reports.
        "model_file": Path(props.get("model_path") or "").name,
        "n_ctx": props.get("default_generation_settings", {}).get("n_ctx"),
        "runs": runs,
        "prompt_tokens": results[0]["prompt_n"],
        "generated_tokens": results[0]["predicted_n"],
        "prefill_tokens_per_s": median("prompt_per_second"),
        "generation_tokens_per_s": median("predicted_per_second"),
        "prefill_ms": median("prompt_ms"),
        "generation_ms": median("predicted_ms"),
    }


def _section(name: str, func: Any, *args: Any) -> dict[str, Any]:
    print(f"\n== {name}")
    try:
        result: dict[str, Any] = func(*args)
    except Exception as exc:
        result = {"error": f"{type(exc).__name__}: {exc}"}
    for key, value in result.items():
        print(f"  {key:<26} {value}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the local ML stack and measure speeds.")
    parser.add_argument("--embedding-model", default="BAAI/bge-small-en-v1.5")
    parser.add_argument("--reranker-model", default="cross-encoder/ms-marco-MiniLM-L6-v2")
    parser.add_argument("--llm-url", default="http://127.0.0.1:8080")
    parser.add_argument("--passages", type=int, default=256)
    parser.add_argument("--skip-embeddings", action="store_true")
    parser.add_argument("--skip-reranker", action="store_true")
    parser.add_argument("--skip-llm", action="store_true")
    args = parser.parse_args(argv)

    report: dict[str, Any] = {"timestamp": datetime.now(UTC).isoformat()}
    report["system"] = _section("System", system_info)
    if not args.skip_embeddings:
        report["embeddings"] = _section(
            "Embeddings", bench_embeddings, args.embedding_model, args.passages, 32
        )
    if not args.skip_reranker:
        report["reranker"] = _section("Reranker", bench_reranker, args.reranker_model, 20, 5)
    if not args.skip_llm:
        # ~4 passage copies ≈ 750 prompt tokens: a realistic RAG prompt size for this hardware.
        report["llm"] = _section("LLM (llama-server)", bench_llm, args.llm_url, 4, 128, 3)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"\nWritten to {OUTPUT.relative_to(REPO_ROOT)}")
    failed = [k for k, v in report.items() if isinstance(v, dict) and "error" in v]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
