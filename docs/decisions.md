# Architecture decision log

Short records of decisions that shape the system. Each entry gives the context, the decision and
its consequences. New entries are added as milestones introduce them.

---

## ADR-001: Run the LLM through `llama-server` over HTTP

**Context.** Inference must use llama.cpp locally on an Intel MacBook with 16 GB of RAM. The
options are `llama-cpp-python` (in-process bindings) or `llama-server` (llama.cpp's HTTP server).

**Decision.** Use `llama-server`. The backend talks to it through a small `LLMProvider` interface
with an `httpx` client.

**Consequences.**
+ The model stays loaded when the API restarts during development (a 2.5 GB reload costs time).
+ Streaming, exact tokenisation (`/tokenize`) and per-request timings come built in.
+ No C++ toolchain is needed to install Python dependencies on an Intel Mac.
+ Models can be swapped without code changes, and the provider could be replaced.
− One more process to run. Readiness reports `degraded` while it is down, and ingestion keeps working.

## ADR-002: Python 3.11 and PyTorch 2.2.2 on Intel macOS

**Context.** PyTorch stopped publishing macOS x86_64 wheels after 2.2.x. Torch 2.2 supports
Python ≤ 3.12 and was built against NumPy 1.x.

**Decision.** Pin Python 3.11, and use `torch==2.2.2` and `numpy<2` **only** on Intel macOS
(environment markers). Linux (Docker and CI) uses current CPU-only torch wheels from the PyTorch
index. Pin `transformers<5` on **every** platform: transformers 5.x disables PyTorch older than 2.6
at import time (found in M0), and one pin everywhere keeps dev, Docker and CI on the same
transformers and sentence-transformers versions. transformers 4.57.6 with sentence-transformers
5.7.0 was verified by running embedding and cross-encoder inference on torch 2.2.2.

**Consequences.** Only torch differs between this machine and Linux. Revisit when the project
moves to Apple Silicon or Linux-only development.

## ADR-003: SQLite first, portable SQLAlchemy 2.0 and Alembic

**Decision.** Use SQLite (WAL mode, foreign keys on, busy timeout) through SQLAlchemy 2.0 with
portable column types, a constraint naming convention and Alembic batch migrations.

**Consequences.** Moving to PostgreSQL means changing `RAG_DATABASE_URL` and adding a driver. No
SQLite-specific SQL is allowed outside `app/database/session.py`.

## ADR-004: Plain ASGI request middleware

**Context.** Answers stream over Server-Sent Events. Starlette's `BaseHTTPMiddleware` wraps
streaming responses and has known problems with them.

**Decision.** Implement request ids, access logging and the final 500 handler as plain ASGI
middleware.

**Consequences.** Slightly more code, but streaming works correctly and every response, including
unhandled failures, carries `X-Request-ID` and the standard error shape.

## ADR-005: Latency budget from measured CPU prefill speed

**Context.** On the development machine (i7-9750H), llama-server processes prompts at ~54 tokens/s
and generates at ~8 tokens/s with Qwen3-4B Q4_K_M (see [performance.md](performance.md)). Prompt
size, not answer length, decides how long a user waits.

**Decision.** Generation (M5) uses a token-counted context budget (default about 1,000 evidence
tokens), keeps a stable system-prompt prefix so the prompt cache can reuse it, and returns the
no-answer fallback without calling the LLM when retrieval relevance is too low. Follow-up query
rewriting is optional.

**Consequences.** Less context per answer means retrieval and reranking precision matter more.
The evaluation framework (M7) measures the effect of the budget on answer quality instead of
assuming it.

## ADR-006: In-process worker for document processing

**Context.** Extraction (and, from M3, embedding) is CPU-bound and takes from milliseconds to
minutes. It must not block HTTP requests. Options: FastAPI `BackgroundTasks`, an in-process thread
pool, or an external queue (Celery/RQ with Redis).

**Decision.** Use a small in-process thread pool (`IngestionWorker`) fed by a queue. Job state
lives in the database: workers claim documents with an atomic `queued → processing` update, and
startup re-queues anything left `queued` or `processing`.

**Consequences.**
+ No extra service or RAM for Redis, and nothing to deploy on a 16 GB laptop.
+ Duplicate submissions are harmless, and work survives restarts (it is re-run, not lost).
− Processing shares the API process. A crash in a native library would take both down.
− It doesn't scale across machines. The documented path is to swap the worker for a queue
  consumer that calls the same `DocumentService.process`.

## ADR-007: Never invent page numbers

**Context.** Citations must point to real locations. PDFs have physical pages. DOCX pagination
is computed by whatever application renders the file, and TXT and Markdown have no pages.

**Decision.** Store `page_number` only for PDFs. Other formats are one unpaginated segment
(`page_number = null`). Citations for them will use section headings and character offsets.

**Consequences.** Citations stay honest. The UI has to handle documents without page numbers.

## ADR-008: PyMuPDF 1.x for PDF extraction

**Context.** PyMuPDF 2.x hard-depends on `pymupdf-layout`, which needs `onnxruntime`, and
onnxruntime has no Intel-macOS wheels. The layout model isn't needed: structure detection here is
our own, deterministic and testable.

**Decision.** Pin `pymupdf>=1.24,<2` (1.28.2 at the time of writing).

**Consequences.** PyMuPDF is **AGPL-3.0** licensed. That is fine for this open-source project, but
a closed-source deployment would need a commercial licence or a different PDF library (e.g. pypdf,
which has weaker layout information).
