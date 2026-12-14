# RAG Knowledge Intelligence

A production-style Retrieval-Augmented Generation platform that runs **entirely locally**: llama.cpp
for inference, open-source embedding and reranking models, hybrid retrieval, grounded answers with
verifiable page-level citations, and an evaluation framework that measures retrieval and answer
quality.

> **Status: in development, Milestone 1 (document ingestion) complete.** This README only describes what
> is implemented. Features, benchmarks and screenshots are added as each milestone lands. The plan
> is in [docs/architecture.md](docs/architecture.md).

## What works today

**Document ingestion (M1)**
- Knowledge bases: create, list, rename, delete (cascades to documents and stored files)
- Multi-file upload of PDF, DOCX, TXT and Markdown, with per-file validation: content must match
  the extension, size limits, zip-bomb protection for DOCX, duplicate detection
- Background processing with status tracking (`queued → processing → ready | failed`), reprocess
  and delete, and recovery of interrupted jobs after a restart
- Extraction that keeps **physical PDF page numbers** and exact character offsets for every block
- Structure detection: headings (from styles, Markdown syntax or PDF/DOCX typography), lists,
  tables, code; running headers, footers and page numbers removed from PDFs
- Clear failure reasons (scanned PDF without OCR, password-protected, too many pages)

**Foundation (M0)**

- FastAPI application factory with typed configuration (`RAG_*` environment variables)
- Structured logging (console or JSON) with per-request correlation ids (`X-Request-ID`)
- Consistent JSON error responses, and safe handling of unhandled exceptions
- SQLAlchemy 2.0 database layer (SQLite in WAL mode, PostgreSQL-ready) and Alembic migrations
- Liveness and readiness endpoints (checks the database and llama-server)
- Scripts to download models, start llama-server and benchmark the local ML stack
- Docker image, Docker Compose, and GitHub Actions CI (ruff, mypy strict, pytest)
- Measured baseline of the local ML stack on an Intel i7-9750H: see [docs/performance.md](docs/performance.md)

## Quick start

Requires Python 3.11 ([uv](https://docs.astral.sh/uv/)) and, for answer generation, llama.cpp.

```bash
cp .env.example .env
cd backend
uv sync                                   # API dependencies plus dev tools
uv run alembic upgrade head               # create or upgrade the database
uv run uvicorn app.main:get_app --factory --reload
```

- API docs: http://127.0.0.1:8000/api/v1/docs (endpoint list in [docs/architecture.md](docs/architecture.md#api))
- Readiness: http://127.0.0.1:8000/api/v1/health/ready

Local model setup (llama.cpp, model downloads, benchmarking) is in [models/README.md](models/README.md).

### Docker

```bash
docker compose up --build                 # backend; llama-server runs natively on the host
```

## Development

```bash
cd backend
uv run pytest                             # tests
uv run ruff check . && uv run ruff format --check .
uv run mypy                               # strict type checking
```

## Technology

| Area | Choice |
|---|---|
| API | Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic |
| LLM inference | llama.cpp `llama-server`, GGUF Q4_K_M models (default: Qwen3-4B-Instruct-2507) |
| Embeddings / reranking | Sentence-Transformers: BGE-small, MiniLM cross-encoder (planned M3–M4) |
| Vector store | Qdrant (planned M3) |
| Document parsing | PyMuPDF 1.x (AGPL-3.0), python-docx, markdown-it-py |
| Frontend | React, TypeScript, Vite, Tailwind CSS (planned M9) |

Design decisions are recorded in [docs/decisions.md](docs/decisions.md).
