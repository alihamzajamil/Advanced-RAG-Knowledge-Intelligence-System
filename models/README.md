# Local models

Model weights are **not committed**. This folder holds them locally:

```
models/
├── llm/   GGUF files served by llama-server
└── hf/    Sentence-Transformers snapshots (embeddings, rerankers, NLI)
```

## 1. Install llama.cpp

```bash
brew install llama.cpp        # provides the `llama-server` binary
llama-server --version
```

Homebrew may have no prebuilt package for your macOS and CPU, in which case it compiles llama.cpp
and its build dependencies (including Node.js) from source, which can take hours on an Intel Mac.
The faster option is an official release build from
[github.com/ggml-org/llama.cpp/releases](https://github.com/ggml-org/llama.cpp/releases)
(`llama-<build>-bin-macos-x64.zip`). Unzip it anywhere and point the launcher at it in `.env`:

```bash
LLM_SERVER_BIN=/absolute/path/to/llama-<build>/llama-server
```

On Linux you can build from source (`cmake -B build && cmake --build build -j`) or use the official
`ghcr.io/ggml-org/llama.cpp:server` image.

## 2. Download models

```bash
cd backend
uv sync --extra ml
uv run --extra ml python ../scripts/download_models.py --list   # see every option and its size
uv run --extra ml python ../scripts/download_models.py           # default set (~2.7 GB)
```

The default set is the LLM, the embedder and the reranker:

| Key | Repository | Size | Role |
|---|---|---|---|
| `llm:qwen3-4b` | unsloth/Qwen3-4B-Instruct-2507-GGUF (Q4_K_M) | 2.50 GB | Default LLM, Apache-2.0 |
| `embed:bge-small` | BAAI/bge-small-en-v1.5 | ~0.13 GB | Default embedder (384-d) |
| `rerank:minilm` | cross-encoder/ms-marco-MiniLM-L6-v2 | ~0.09 GB | Default reranker |

Optional models for experiments: `llm:qwen2.5-1.5b` (fast), `llm:llama3.2-3b`, `llm:qwen2.5-7b`
(quality, slow on CPU), `embed:bge-base`, `embed:e5-small`, `rerank:bge-base`, `nli:deberta-small`.

## 3. Start the LLM server

```bash
scripts/run_llama_server.sh        # reads LLM_* from .env, defaults shown in .env.example
```

Then `GET http://127.0.0.1:8000/api/v1/health/ready` on the backend reports `llm_server: ok`.

## 4. Measure this machine

```bash
cd backend
uv run --extra ml python ../scripts/check_environment.py
```

This writes `evaluation/benchmarks/environment.local.json`, which contains embedding throughput,
reranker latency and llama-server prefill and generation speed.

## Memory guide (16 GB machine)

| Configuration | Resident memory |
|---|---|
| Qwen3-4B Q4_K_M, 8k context | **~5.2 GB measured** (KV cache ~144 KB per token, so ~1.2 GB at 8k) |
| Qwen3-4B Q4_K_M, 4k context | ~4.6 GB (estimated from the measured KV cost) |
| Backend with torch, embedder and reranker | **~0.6 GB measured** |

The measured speeds for this hardware are in [docs/performance.md](../docs/performance.md).
