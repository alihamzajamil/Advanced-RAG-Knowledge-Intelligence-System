# Architecture

> Status: describes the target architecture. Sections are marked with the milestone that
> implements them, and this document is updated as each one lands.

## Overview

```mermaid
flowchart LR
  UI[React + Vite UI] -->|REST + SSE| API[FastAPI API layer]
  API --> ING[Ingestion service]
  API --> QA[Answer service]
  API --> EVAL[Evaluation engine]
  API --> OBS[Observability]

  ING --> EXT[Extraction: PyMuPDF / python-docx / text]
  EXT --> CHK[Chunking engine]
  CHK --> EMB[Embedding service + cache]
  EMB --> VS[(Qdrant)]
  CHK --> KW[(BM25 index)]
  ING --> DB[(SQLite / Postgres)]

  QA --> QR[Follow-up query rewriting]
  QR --> RET[Dense + BM25 → RRF + filters]
  RET --> RR[Cross-encoder reranker]
  RR --> CTX[Context assembly + token budget + relevance gate]
  CTX --> GEN[LLM service → llama-server]
  GEN --> CIT[Citation parsing + validation]
  CIT --> VER[Optional NLI verification]
```

## Components and milestones

| Component | Package | Milestone |
|---|---|---|
| Configuration, logging, errors, request context | `app/core` | M0 ✅ |
| Database engine, sessions, migrations | `app/database`, `alembic/` | M0 ✅ |
| Health and readiness API | `app/api/health.py` | M0 ✅ |
| Knowledge bases, upload, extraction, structure detection | `app/services/ingestion` | M1 ✅ |
| Chunking strategies and comparison | `app/services/chunking` | M2 |
| Embeddings, cache, vector store | `app/services/embeddings`, `app/services/vectorstore` | M3 |
| Dense, BM25, hybrid (RRF) retrieval and reranking | `app/services/retrieval`, `app/services/reranking` | M4 |
| Context assembly, LLM client, generation, citations | `app/services/{context,llm,generation,citations}` | M5 |
| Conversations | `app/services/conversations` | M6 |
| Evaluation framework | `app/services/evaluation`, `evaluation/` | M7 |
| Tracing and performance metrics | `app/services/observability` | M8 |
| Frontend | `frontend/` | M9–M10 |

## Foundation (M0)

**Application factory.** `app.main.create_app(settings)` builds the app, and shared resources
(engine, session factory, pooled `httpx.AsyncClient`) are created in the lifespan and kept on
`app.state`. Handlers reach them through dependencies, so tests build an isolated app with their
own `Settings` (temporary data directory, unreachable LLM URL).

**Configuration.** One `Settings` object (pydantic-settings) reads `RAG_*` variables. Nested groups
use `__`, for example `RAG_LLM__BASE_URL`. No module reads `os.environ` directly.

**Request context.** Plain ASGI middleware (ADR-004) assigns or accepts an `X-Request-ID`,
validated against `[A-Za-z0-9._-]{1,64}` to prevent log injection. It binds the id to structlog
context variables, logs one `http.request` line with status and duration, and turns unhandled
exceptions into a generic JSON 500 without leaking internals.

**Errors.** Every error response has the shape
`{"error": {"code", "message", "request_id", "details?"}}`. Services raise `AppError` subclasses
(`NotFoundError`, `ConflictError`, ...), and the API layer maps them to HTTP status codes.

**Health.** `GET /api/v1/health` is liveness (no I/O). `GET /api/v1/health/ready` checks the
database (required, 503 if down) and llama-server's `/health` (optional; `degraded` with HTTP 200
when it is down or still loading the model).

## Document ingestion (M1)

```mermaid
flowchart LR
  U[Upload: multipart, many files] --> S[Stage: stream to temp file,<br/>SHA-256, size limit]
  S --> V[Validate: extension + magic bytes,<br/>zip-bomb limits, text decoding]
  V -->|rejected| R[Per-file rejection<br/>in response]
  V --> D{Duplicate in KB?}
  D -->|yes| R
  D -->|no| C[Commit file under generated key<br/>+ document row: queued]
  C --> Q[(Worker queue)]
  Q --> W[Worker thread: claim<br/>queued → processing]
  W --> X[Extract: PyMuPDF / python-docx /<br/>markdown-it / text]
  X --> M[PDF: drop running headers,<br/>footers, page numbers]
  M --> H[Heading detection:<br/>styles or typography]
  H --> N[Clean + normalise]
  N --> A[Assemble pages + exact offsets]
  A --> P[(document_pages)]
  P --> RD[status: ready]
  X -->|ExtractionError| F[status: failed + reason]
```

**Upload.** `POST /knowledge-bases/{id}/documents` accepts up to `max_files_per_upload` files.
Each file is handled on its own: valid files are stored and queued (`202`), invalid ones are
listed under `rejected` with a code (`unsupported_file_type`, `content_mismatch`, `file_too_large`,
`empty_file`, `duplicate_document`, `invalid_file`). When every file is rejected the response is
`422 no_valid_files`. Uploads stream to a staging file while being hashed, and stop as soon as they
exceed the size limit, so oversized files are never fully written.

**Validation.** The extension says which format a file claims to be, and the content must prove
it: the PDF signature, a ZIP containing `word/document.xml` for DOCX (with bounded entry count,
expanded size and compression ratio, which protects against zip bombs), and decodable text with no
NUL bytes for TXT and Markdown. Files are stored as `<kb_id>/<doc_id>.<ext>`. User filenames are
sanitised display metadata only and never reach the filesystem.

**Processing.** An in-process worker (ADR-006) claims a document with an atomic
`queued → processing` update, so duplicate submissions are harmless. It runs the extraction
pipeline and stores the pages. Expected failures (scanned PDF, password protection, too many
pages, no text) set `failed` with a user-facing reason. Unexpected exceptions are logged and
recorded as `internal_error` without internal details. On startup, documents left `queued` or
`processing` are re-queued. If a document is deleted mid-processing, its result is discarded.

**Extraction and structure.**

| Format | Pages | Headings | Other structure |
|---|---|---|---|
| PDF | Physical pages, 1-based; empty pages kept so numbering always matches | Typography: size ≥ 1.15 × body size, or a bold single line; levels by size | Side-by-side lines become table rows; running headers, footers and page numbers removed |
| DOCX | One unpaginated segment (`page_number = null`) | `Heading N` / `Title` styles; typography fallback for hand-formatted files | Numbered or `List` paragraphs are list items; tables become ` \| `-separated rows |
| Markdown | One unpaginated segment | ATX/setext headings (parsed, so `#` in code fences is ignored) | Lists, code blocks, tables; front matter and raw HTML skipped |
| TXT | One unpaginated segment | None inferred | Paragraphs split on blank lines |

Page numbers are only stored when the format really has them (ADR-007).

**Header and footer removal (PDF).** A block counts as a page margin only if it lies in the top or
bottom 10% of the page, is short, and is set no larger than body text. It is removed if it looks
like a page number, or if the same text (ignoring digits and case) appears in the margins of at
least half of the pages, and on at least 3 pages.

**Offsets.** Pages are assembled from cleaned blocks, so offsets are exact by construction:
`page.text[start:end]` is the block text, and the full document text is the pages joined by
`"\n\n"`, with each page starting at its `char_start`. Offsets refer to the cleaned text that is
stored, shown in citations and embedded, not to the bytes of the original file.

### API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/knowledge-bases` | Create (names unique, case-insensitive) |
| GET | `/api/v1/knowledge-bases` | List with document counts |
| GET / PATCH / DELETE | `/api/v1/knowledge-bases/{id}` | Read, rename or describe, delete (cascades to documents and files) |
| POST | `/api/v1/knowledge-bases/{id}/documents` | Upload one or more files (multipart field `files`) |
| GET | `/api/v1/knowledge-bases/{id}/documents?status=` | List documents, optionally by status |
| GET / DELETE | `/api/v1/documents/{id}` | Status, metadata, timings, warnings; delete with file |
| GET | `/api/v1/documents/{id}/pages?offset=&limit=` | Extracted pages with blocks and offsets |
| POST | `/api/v1/documents/{id}/reprocess` | Re-run extraction (`409` while queued or processing) |

### Known limitations

- **No OCR.** Scanned PDFs fail with a clear reason. Image-only pages in mixed PDFs are kept, empty
  (numbering preserved), and listed in the document's warnings.
- **PDF table cells are approximate.** Rows are detected reliably, but PyMuPDF may merge adjacent
  cells that sit close together ("Engineering 210 | 290"). All the text is kept.
- **Typography heuristics are heuristics.** Unusual layouts (multi-column pages, decorative large
  text) can produce wrong headings. Content is never lost, only its structure label.
- **DOCX tables come only from real Word tables.** Some converters (e.g. macOS `textutil`) flatten
  tables into one paragraph per cell.
- **Headers and footers repeated on fewer than 3 pages are kept** (by design: too little evidence).
- **Duplicate detection is exact (SHA-256).** A re-saved copy of the same document counts as new.
