# Performance baseline

Measured numbers only. Each section gives the hardware, the exact configuration and the command
used, so the numbers can be reproduced and compared over time.

## M0 baseline: local ML stack (2026-12-14)

**Hardware.** Intel Core i7-9750H (6 cores / 12 threads, AVX2, no AVX-512), 16 GB RAM, macOS 26.3.
CPU-only inference.

**Software.** Python 3.11.15, torch 2.2.2 (MKL, 6 threads), transformers 4.57.6,
sentence-transformers 5.7.0, llama.cpp build 12977 (official macOS x64 release).

**Command.** `cd backend && uv run --extra ml python ../scripts/check_environment.py`, with
llama-server started by `scripts/run_llama_server.sh` (`--ctx-size 8192 --threads 6 --parallel 1`).
Raw output: [`evaluation/benchmarks/environment-i7-9750H.json`](../evaluation/benchmarks/environment-i7-9750H.json).

| Component | Model | Workload | Result |
|---|---|---|---|
| Embedding | bge-small-en-v1.5 (384-d) | 256 passages × 146 tokens, batch 32 | **35.6 passages/s** (~5,200 tokens/s) |
| Reranking | ms-marco-MiniLM-L6-v2 | 20 query–passage pairs | **302 ms** median of 5 |
| LLM prefill | Qwen3-4B-Instruct-2507 Q4_K_M | 580-token prompt, prompt cache off | **54 tokens/s** (10.7 s) |
| LLM generation | Qwen3-4B-Instruct-2507 Q4_K_M | 128 tokens, temperature 0 | **7.9 tokens/s** |

| Process | Resident memory |
|---|---|
| llama-server, Qwen3-4B Q4_K_M, 8k context | ~5.2 GB (weights ~2.3 GB plus KV cache ~1.2 GB plus compute buffers) |
| Python with torch, embedder and reranker loaded | ~0.6 GB peak |

**Measurement conditions.** Other processes were running (an iOS Simulator runtime, desktop apps).
Repeated runs agreed within about 7%. A run taken while Homebrew was compiling in the background
was 7–8× slower and was discarded. Treat these as single-machine figures, not general claims.

## What this means for the design

1. **Prefill dominates latency.** At ~54 tokens/s, every 1,000 prompt tokens adds about 18 s
   before the first token appears. Answer generation (M5) therefore needs:
   - a tight default context budget of about 800–1,200 tokens of retrieved evidence, enforced
     with exact token counts from llama-server's `/tokenize`;
   - a fixed system prompt as the prompt prefix, so llama-server's prompt cache reuses it between
     requests;
   - the no-answer fallback to skip the LLM entirely when retrieval relevance is below the
     threshold.
2. **Follow-up query rewriting costs a full LLM call** (about 3–5 s even for short prompts). It
   will be configurable and skipped for questions that are already standalone.
3. **Reranking 20 candidates costs ~0.3 s**, about 1% of a typical answer's latency, so reranking
   stays enabled by default. bge-reranker-base (12× the parameters) will be measured in M4 before
   it is considered.
4. **Ingestion embeds ~5,200 tokens/s**, so a 100-page document (~50k tokens) takes about 10 s.
   That is acceptable for background processing. Semantic chunking (M2) embeds every sentence,
   which adds about the same cost again.
5. **KV-cache memory is significant.** Qwen3-4B uses about 144 KB per token of context. A 4k
   context or a q8_0 KV cache would save about 0.6 GB if memory gets tight.
