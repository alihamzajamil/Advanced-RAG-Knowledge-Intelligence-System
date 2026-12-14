"""Download local model weights from the Hugging Face Hub.

GGUF LLM files go to ``models/llm/``. Sentence-Transformers models (embeddings, rerankers, NLI)
are snapshotted into ``models/hf/`` so the backend can run fully offline afterwards.

Run from the backend environment (needs the ``ml`` extra for ``huggingface_hub``)::

    cd backend
    uv run --extra ml python ../scripts/download_models.py --list
    uv run --extra ml python ../scripts/download_models.py llm:qwen3-4b embed:bge-base
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LLM_DIR = REPO_ROOT / "models" / "llm"
HF_DIR = REPO_ROOT / "models" / "hf"


@dataclass(frozen=True)
class ModelSpec:
    repo_id: str
    approx_size_gb: float
    description: str
    filename: str | None = None  # set for single-file GGUF downloads


MODELS: dict[str, ModelSpec] = {
    # --- LLMs (GGUF, Q4_K_M) ---------------------------------------------------------------
    "llm:qwen3-4b": ModelSpec(
        "unsloth/Qwen3-4B-Instruct-2507-GGUF",
        2.50,
        "Default LLM. Qwen3 4B Instruct 2507 (non-thinking), Apache-2.0.",
        "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
    ),
    "llm:qwen2.5-1.5b": ModelSpec(
        "Qwen/Qwen2.5-1.5B-Instruct-GGUF",
        1.12,
        "Fast tier. Qwen2.5 1.5B Instruct, Apache-2.0.",
        "qwen2.5-1.5b-instruct-q4_k_m.gguf",
    ),
    "llm:llama3.2-3b": ModelSpec(
        "bartowski/Llama-3.2-3B-Instruct-GGUF",
        2.02,
        "Alternative. Llama 3.2 3B Instruct, Llama 3.2 Community License.",
        "Llama-3.2-3B-Instruct-Q4_K_M.gguf",
    ),
    "llm:qwen2.5-7b": ModelSpec(
        "bartowski/Qwen2.5-7B-Instruct-GGUF",
        4.68,
        "Quality tier (slow on CPU). Qwen2.5 7B Instruct, Apache-2.0.",
        "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
    ),
    # --- Embedding models ------------------------------------------------------------------
    "embed:bge-small": ModelSpec("BAAI/bge-small-en-v1.5", 0.13, "Default embedder, 384-d, MIT."),
    "embed:bge-base": ModelSpec("BAAI/bge-base-en-v1.5", 0.44, "Larger embedder, 768-d, MIT."),
    "embed:e5-small": ModelSpec("intfloat/e5-small-v2", 0.13, "Comparison embedder, 384-d, MIT."),
    # --- Rerankers ---------------------------------------------------------------------------
    "rerank:minilm": ModelSpec(
        "cross-encoder/ms-marco-MiniLM-L6-v2", 0.09, "Default reranker, Apache-2.0."
    ),
    "rerank:bge-base": ModelSpec(
        "BAAI/bge-reranker-base", 1.1, "Higher-quality, slower reranker, MIT."
    ),
    # --- Verification ------------------------------------------------------------------------
    "nli:deberta-small": ModelSpec(
        "cross-encoder/nli-deberta-v3-small", 0.57, "NLI model for faithfulness, Apache-2.0."
    ),
}

DEFAULT_SET = ["llm:qwen3-4b", "embed:bge-small", "rerank:minilm"]

# Only fetch what Sentence-Transformers needs (skip ONNX/OpenVINO/TF/Flax duplicates).
SNAPSHOT_PATTERNS = [
    "*.json",
    "*.txt",
    "*.model",
    "*.safetensors",
    "1_Pooling/*",
    "README.md",
]


def local_name(repo_id: str) -> str:
    """Directory name used under models/hf/ for a repository."""
    return repo_id.replace("/", "--")


def download(key: str) -> Path:
    from huggingface_hub import hf_hub_download, snapshot_download

    spec = MODELS[key]
    if spec.filename:
        LLM_DIR.mkdir(parents=True, exist_ok=True)
        path = hf_hub_download(spec.repo_id, spec.filename, local_dir=LLM_DIR)
        return Path(path)
    target = HF_DIR / local_name(spec.repo_id)
    snapshot_download(spec.repo_id, local_dir=target, allow_patterns=SNAPSHOT_PATTERNS)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("models", nargs="*", help=f"model keys (default: {' '.join(DEFAULT_SET)})")
    parser.add_argument("--list", action="store_true", help="list available model keys and exit")
    args = parser.parse_args(argv)

    if args.list:
        for key, spec in MODELS.items():
            print(f"{key:<20} ~{spec.approx_size_gb:>5.2f} GB  {spec.repo_id}")
            print(f"{'':<29}{spec.description}")
        return 0

    keys = args.models or DEFAULT_SET
    unknown = [key for key in keys if key not in MODELS]
    if unknown:
        parser.error(f"unknown model key(s): {', '.join(unknown)} (see --list)")

    total = sum(MODELS[key].approx_size_gb for key in keys)
    print(f"Downloading {len(keys)} model(s), ~{total:.2f} GB in total (cached files are skipped).")
    for key in keys:
        print(f"-> {key} ({MODELS[key].repo_id})")
        print(f"   saved to {download(key)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
