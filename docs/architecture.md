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
  API --> OBS[Observability: traces + dashboard API]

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
| Chunking strategies and comparison | `app/services/chunking`, `app/services/text` | M2 ✅ |
| Embeddings, cache, vector store | `app/services/embeddings`, `app/services/vectorstore` | M3 ✅ |
| Dense, BM25, hybrid (RRF) retrieval and reranking | `app/services/retrieval`, `app/services/reranking` | M4 ✅ |
| Evidence selection, LLM client, generation, citations | `app/services/llm`, `app/services/generation` | M5 ✅ |
| Conversations | `app/services/conversations` | M6 ✅ |
| Evaluation framework | `app/services/evaluation`, `evaluation/` | M7 ✅ |
| Tracing and performance metrics | `app/services/observability` | M8 ✅ |
| Web app: knowledge bases, documents, chat with citations | `frontend/` | M9 ✅ |
| Web app: evaluation workspace, search and chunking comparisons, performance dashboard, settings | `frontend/` | M10 ✅ |
| Hardening: rate limiting, prompt-injection defences, security review, full Docker Compose, final CI, README | `app/core/rate_limit.py`, `app/services/generation/injection.py`, `frontend/Dockerfile`, `docker-compose.yml`, `docs/security.md` | M11 ✅ |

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

## Chunking (M2)

Processing now runs **extract → chunk** and stores pages and chunks in one transaction, so a
reader never sees pages from one run with chunks from another.

```mermaid
flowchart LR
  P[Extracted pages + blocks] --> V[DocumentView: one text,<br/>page map, heading tree]
  V --> T[Tokenise once:<br/>embedding model tokenizer]
  T --> S{Strategy picks<br/>cut points}
  S --> F[Shared finalisation: trim,<br/>hard max, merge small chunks]
  F --> C[(chunks: text, offsets, tokens,<br/>pages, section path)]
```

**One coordinate system.** Chunk offsets are document-level offsets into the pages joined by a
blank line, the same coordinates as `DocumentPage.char_start`. Every chunk is an exact slice
(`text == document_text[char_start:char_end]`, enforced by tests for every strategy), so a
citation can always be traced to the stored page text.

**Sizes in the embedder's tokens.** By default sizes count tokens of the embedding model's own
tokenizer, which is what actually hits its 512-token limit. Tokenizer offsets map back to the
original text even where it normalises (e.g. strips accents). `size_unit: words` is available
for model-independent experiments.

**Strategies decide only where to cut.** Shared finalisation then makes them comparable:

| Strategy | How it cuts | Overlap | Strengths and costs |
|---|---|---|---|
| `fixed` | Token windows | Exact, in tokens | Baseline. Ignores structure and cuts mid-sentence. |
| `recursive` | Coarsest boundary that fits: paragraph, line, sentence, word, token | Whole pieces up to the limit | Good default for unstructured text. |
| `semantic` | Embeds each sentence and cuts where similarity to the next drops (percentile threshold) | None | Follows topic shifts. Costs a full embedding pass per document (see below). |
| `structure` (default) | Section by section, keeping blocks whole and headings with their text | Only inside oversized blocks | Never mixes sections unless one is below `min_chunk_size`. Best citations. |

After the strategy runs, finalisation splits anything above `max_chunk_size` (default 480,
below the model limit). It then merges chunks smaller than `min_chunk_size` into a neighbour
when they fit, and attaches token count, first and last physical page, and the section path.
The section path is taken at the chunk's first content block, not its first heading.

**Settings per knowledge base.** `ChunkingConfig` is validated (overlap < size,
min ≤ size ≤ max, known strategy, no unknown fields). A knowledge base either has its own config
or uses the server default (`RAG_CHUNKING__*`). Each document records the exact config its chunks
were built with. Changing a knowledge base's config does not rewrite anything: affected documents
are reported as `stale_document_count` until `POST /knowledge-bases/{id}/reprocess` re-runs them.

**Comparison without guessing.** Preview and compare run on stored pages and store nothing.
They report structural facts only:

| Statistic | Meaning |
|---|---|
| `coverage` | Share of non-whitespace text inside a chunk. Anything below 1.0 means text was lost. |
| `redundancy` | Extra tokens from overlap (0.13 = 13% more to embed and index). |
| `sentence_boundary_rate` / `block_boundary_rate` | Share of cuts that fall at a sentence or block end. |
| `multi_section_count` / `multi_page_count` | Chunks mixing sections, or spanning a page break. |
| `tokens` | min, max, mean, median, p90, stdev; counts below the minimum and above the maximum. |

Which strategy *retrieves* best is measured by the evaluation framework (M7) on labelled
questions, not estimated here.

**Measured on the i7-9750H** (northwind.pdf, 722 tokens, chunk size 128):

| Strategy | Chunks | Redundancy | Cuts at sentence end | Chunks mixing sections | Time |
|---|---|---|---|---|---|
| fixed (overlap 16) | 7 | 0.133 | 0% | 4 | 4 ms |
| recursive (overlap 16) | 8 | 0.011 | 100% | 1 | 4 ms |
| semantic | 8 | 0 | 100% | 1 | ~730 ms warm (+12.6 s one-time model load) |
| structure (overlap 16) | 8 | 0 | 100% | 1 | 3 ms |

The one mixed chunk in recursive, semantic and structure is the "Headcount" section (a heading
and a small table), below `min_chunk_size` and therefore joined to its neighbour.

### API (M2 additions)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/documents/{id}/chunks?offset=&limit=` | Stored chunks with offsets, pages, section path |
| POST | `/api/v1/documents/{id}/chunking/preview` | Chunk with any config; returns stats and chunks; stores nothing |
| POST | `/api/v1/documents/{id}/chunking/compare` | Statistics for up to 6 configs side by side |
| POST | `/api/v1/knowledge-bases/{id}/reprocess?only_stale=` | Re-run processing (default: stale documents only) |
| POST / PATCH | `/api/v1/knowledge-bases[/{id}]` | Now accept `chunking` (PATCH `null` reverts to the default) |

### Known limitations

- **Semantic chunking is expensive.** It embeds every sentence once just to place cuts:
  ~35 sentences/s on this CPU, so a 100-page document (~2,500 sentences) adds roughly a minute.
  It is not the default for that reason.
- **The sentence splitter is rule-based.** It handles abbreviations, initials, decimals and
  quotes, but not every case (e.g. "U.S. Army" may split). This affects recursive and semantic
  cut points and the boundary statistics, never text coverage.
- **Overlap is approximate for recursive and structure.** Whole pieces are carried over, so a
  paragraph larger than the overlap is not repeated (redundancy 0.011 above, against 0.133 for
  fixed windows).
- **Merging tiny sections trades section purity for chunk quality.** Their section path is that
  of their first content.
- **Changing chunking needs reprocessing.** That also re-runs extraction, which is cheap next to
  embedding (M3).

## Embeddings and vector index (M3)

Processing is now **extract → chunk → embed → index → publish**.

```mermaid
flowchart LR
  C[Chunks] --> I[Embedding input:<br/>title > section + text]
  I --> K{Embedding cache<br/>sha256 model, kind, text}
  K -->|hit| V[Vectors]
  K -->|miss| E[bge-small on CPU] --> V
  V --> Q1[1. Upsert to Qdrant<br/>new chunk ids]
  Q1 --> D[2. DB transaction:<br/>pages, chunks, status=ready]
  D --> Q2[3. Delete the document's<br/>previous vectors]
```

**Two stores, one view.** The database holds chunk text and metadata and is the source of truth.
Qdrant holds the vector, `knowledge_base_id` and `document_id`. Publishing follows the order
above, and search joins vector hits back to database chunks of *ready* documents:

- Before step 2, new vectors point to chunk ids the database doesn't have yet, so they are
  invisible.
- After step 2, the old vectors point to deleted chunks and are invisible.

So exactly one generation of a document is visible at any moment, with no gap during
reprocessing. A crash between steps leaves only orphan vectors. Search ignores them (and
over-fetches 10 candidates to compensate), and the next run removes them. Failed and deleted
documents and knowledge bases have their vectors removed. If removal fails it is logged, never
fatal.

**One collection per embedding model** (`rag_chunks__baai-bge-small-en-v1-5`). Vectors from
different models are never compared. Knowledge bases share the collection and are separated by
payload filter, which lets one search cover several of them. A collection that holds a different
dimension raises a clear `embedding_dimension_mismatch` error instead of corrupting the index.
Documents record their embedding model, and a model change makes them `stale` until the
knowledge base is reprocessed.

**Embedded or server Qdrant.** By default Qdrant runs embedded in the API process, with files
under `data/qdrant`: exact (brute-force) search and no extra service or RAM. That is right for a
laptop-scale corpus. Setting `RAG_VECTOR_STORE__URL` uses a Qdrant server (HNSW index, payload
indexes); docker-compose runs one. CI runs the vector-store tests against both.

**Embedding input.** Each chunk is embedded as `document title > section path` followed by its
text, because a chunk like "It rose 18%." is ambiguous alone. The stored text and citations are
unchanged. Model instructions are applied per the model card: bge v1.5 prefixes *queries* with
"Represent this sentence for searching relevant passages: ", and e5 uses "query: " and
"passage: ". Both are configurable, and M7 will measure each choice.

**Embedding cache.** Vectors are cached in the database under
`sha256(model, kind, embedding input)`. Reprocessing (for a chunking change, say) only embeds
new text, and identical text in different documents is embedded once. Queries are not cached.

**Measured on the i7-9750H** (smoke corpus: 4 documents, 10 chunks):

| Run | Embedding time per document |
|---|---|
| First document after start (includes loading bge-small) | 15.9 s |
| Later documents, cold cache | 15–47 ms |
| Full reprocess, warm cache (model not even loaded) | 1–4 ms |
| Dense search: query embedding + vector search + DB join | ~20 ms |

Steady-state embedding throughput is the M0 baseline (35.6 passages/s, ~5,200 tokens/s), in
[performance.md](performance.md).

**Citations across merged sections.** A chunk records every section its content comes from
(`section_paths`), not only its primary `section_path`. When a small section is merged into its
neighbour, citations can still name it (e.g. "Headcount" inside a "Risks and Outlook" chunk).

### API (M3 additions)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/knowledge-bases/{id}/search` | Dense search: `query`, `top_k` (≤ 50), optional `document_ids`; hits with citation data and timings |
| GET | `/api/v1/health/ready` | Now also checks the vector store (required: 503 when down) |

Documents now report `embedding_model` and `processing_stats` (ms per stage, cache hits and
misses). Knowledge bases report `embedding_model` and `indexed_chunk_count`.

### Known limitations

- **The first document after a restart pays the model load** (~16 s here). The model is loaded
  lazily so the API starts instantly and uses no memory for it until needed.
- **Embedded Qdrant searches by brute force** and keeps vectors in memory. That's fine for tens
  of thousands of chunks; beyond that, use the server.
- **Embedded Qdrant takes a file lock,** so only one API process can use a data directory.
- **The cache grows without limit** (one row per distinct chunk text per model: ~1.5 KB for
  384 dimensions). There is no eviction yet.
- **Changing the query or passage prefix doesn't mark documents stale.** Only the model name
  and the embedding-input format version are recorded. Reprocess with `only_stale=false` after
  changing a prefix.

## Retrieval and reranking (M4)

```mermaid
flowchart LR
  Q[Query] --> D[Dense: bge query embedding<br/>→ Qdrant cosine, top 50]
  Q --> K[Keyword: SQLite FTS5 BM25<br/>top 50]
  D --> R[Resolve in DB:<br/>ready documents only]
  K --> R
  R --> F[Reciprocal Rank Fusion<br/>k = 60]
  F --> X[Cross-encoder rerank<br/>top 20, MiniLM-L6]
  X --> H[Top k hits with every<br/>component score]
```

**Modes.** `dense`, `keyword` or `hybrid` (the default), each with or without reranking
(default on), chosen per request. Keyword-only search never loads the embedding model.

**Keyword index: BM25 with SQLite FTS5.** An external-content FTS5 table over `chunks` (no
duplicated text), kept in sync by triggers, so keyword search is transactionally consistent with
the chunks. Analysis: Unicode words, lower-cased, accents folded, Porter stemming ("rotating"
matches "rotate"). It indexes chunk text and section headings (weight 0.5), with Okapi BM25
(k1 = 1.2, b = 0.75). Queries keep their meaningful words (stopwords removed, at most 32), and
each word is quoted: user input can never inject FTS syntax.

The index is *derived data owned by the app*, not by migrations (Alembic ignores it). At startup
the app creates it if missing and checks that every chunk is indexed under its current rowid,
rebuilding it otherwise. A batch migration that recreates `chunks` (dropping its triggers) is
therefore repaired automatically; a test covers exactly that case.

**Fusion: Reciprocal Rank Fusion.** `score = Σ weight / (60 + rank)`. It uses only ranks, so
cosine similarities and BM25 scores never need normalising, and chunks found by both retrievers
rise. Weights are configurable (default 1:1).

**Reranking: cross-encoder.** `ms-marco-MiniLM-L6-v2` reads query and passage together and
reorders the top 20 fused candidates (at least `top_k`). Its logit goes through a sigmoid, giving
a 0–1 relevance score. The passage it reads is the same contextual text that was embedded
(`title > section; other sections` + chunk). Each hit reports dense, keyword, fusion and rerank
scores and ranks, so every result can be explained.

**Measured on the i7-9750H** (smoke corpus, warm models):

| Stage | Time |
|---|---|
| Query embedding | 15–19 ms |
| Dense search (embedded Qdrant) | ~1 ms |
| Keyword search (FTS5) | ~0.5 ms |
| Resolve in DB | ~1.5 ms |
| Rerank 10 candidates (~180 tokens each) | 320–400 ms |

Reranking dominates. At the default 20 candidates expect roughly 0.6–0.8 s on this CPU
(M0 measured 302 ms for 20 shorter pairs). `rerank: false` or a smaller `rerank_candidates`
trades accuracy for speed.

**What the reranker's scores mean (measured, not assumed):**

| Question against the handbook | Correct passage | Others |
|---|---|---|
| Same wording as the text ("days of annual leave… employees") | 0.9997 | 0.0000 |
| Paraphrase ("holiday time… staff") | 0.046 | 0.0000 |
| Exact code ("XK-4471") | 0.9994 | 0.0000 |
| Off-topic ("capital of France") | — | 0.0000 for all |

Separation is sharp, but paraphrases score low in *absolute* terms. M5's "not enough evidence,
don't answer" rule therefore cannot use a 0.5 cut-off; it needs a low threshold (around 0.01),
to be calibrated in M7. On the same off-topic question, dense search alone still returned a chunk
with cosine 0.364 (bge similarities have a high floor). That is why the threshold is on the
reranker score, not on cosine similarity.

**Index-format versioning.** Documents record `index_version` (the embedding-input format).
When the format changes, documents become stale and a reprocess re-embeds only chunks whose input
actually changed: the M4 header change re-embedded 1 of 4 chunks per document, and the rest came
from the cache.

### API (M4 changes)

`POST /api/v1/knowledge-bases/{id}/search` accepts `mode` (`dense` | `keyword` | `hybrid`) and
`rerank`. Responses report the mode, whether reranking ran, the models used, candidate counts per
stage, timings per stage, and per hit the dense, keyword, fusion and rerank scores and ranks.

### Known limitations

- **Tables rank poorly with the cross-encoder.** For "How many engineers were there in 2025?"
  the reranker prefers prose mentioning "120 new hires in engineering" (0.040) over the headcount
  table that answers it (0.007), although dense search ranked the table first. ms-marco models
  are trained on web prose. A better table linearisation ("Engineering: 2024 = 210,
  2025 = 290") would need exact cell boundaries, which PDF extraction only approximates (M1).
  M7 will measure how often this matters before anything is tuned.
- **Reranking costs ~0.3–0.8 s per query on this CPU,** the largest share of retrieval latency.
- **The keyword index is SQLite-only (FTS5).** PostgreSQL would need its own implementation
  (e.g. `tsvector`); the app refuses to start with a clear error rather than run without one.
- **Stopwords and stemming are English-only.**
- **RRF weights, `k` and candidate counts are standard defaults, not tuned.** Tuning belongs in
  M7, with an evaluation set.

## Grounded answer generation (M5)

```mermaid
flowchart LR
  Q[Question] --> R[Hybrid retrieval<br/>+ rerank, top 10]
  R --> G{Best rerank<br/>score ≥ 0.01?}
  G -- no --> N[Refuse: insufficient evidence<br/>no LLM call]
  G -- yes --> E[Evidence: near-duplicates removed,<br/>≤ 1,000 LLM tokens, ≤ 6 sources]
  E --> P[Prompt: fixed system rules +<br/>numbered sources + question]
  P --> L[llama-server<br/>Qwen3-4B, streamed]
  L --> C[Citations resolved,<br/>grounding checks]
```

`POST /api/v1/knowledge-bases/{id}/ask` returns either JSON or (`"stream": true`) Server-Sent
Events: `sources` (the evidence, sent before generation starts), `token` deltas, and `done` (the
full response), or `error`.

**Evidence gate.** If retrieval finds nothing, or the best cross-encoder score is below
`min_rerank_score` (0.01), the API answers "I could not find sufficient information in your
uploaded documents to answer this question." without calling the LLM. Every refusal uses that
sentence; `refusal_reason` says which check produced it. That saves a
~20 s prompt and avoids inviting the model to improvise. The threshold comes from M4
measurements: paraphrased matches scored ~0.05, off-topic questions ~0.00002. With reranking
off there is no calibrated score to gate on, so the response carries an
`evidence_gate_disabled_without_reranking` warning.

**Evidence selection.**
- Hits are taken in rank order while they fit a budget of 1,000 tokens, counted exactly with
  the served model's tokenizer (llama-server `/tokenize`). A hit that doesn't fit is skipped, and
  smaller later hits may still fit. The best hit is always included.
- Near-duplicates (word-set Jaccard ≥ 0.9) are used once. On the smoke corpus the PDF and DOCX
  copies of each section score 1.000 while every other pair scores below 0.5. Every real question
  there skipped 2–4 duplicates and used the budget for distinct sections instead.

**Prompt.** The system message is identical for every request, so llama-server's prompt cache
reuses it (measured: 167–179 cached tokens on a new question). The rules are: use only the
sources; cite every factual sentence as `[Source n]` (the format the spec asks for; the parser
also accepts `[n]` and `[Sources 1, 2]`); distinguish facts from conclusions the sources don't
state directly; reply exactly `NOT_FOUND` if the sources don't contain the answer; answer
partially and say what is missing; copy numbers exactly. The sentinel
is detected reliably, and while streaming it is held back, so clients never see a partial
`NOT_FOUND`.

**Citations and grounding checks.** These are deterministic heuristics reported with every
answer, not proof of faithfulness; M7 measures how well they agree with judged answers.
- Citation numbers are resolved to sources. Numbers with no such source are reported as
  `invalid_citations`.
- `uncited_sentences`: claims (three or more words, not list headers) with no valid citation.
- `unsupported_numbers`: numbers in a sentence that appear in none of the sources it cites,
  which catches the most damaging kind of hallucination in document Q&A.
- `lexical_support`: the share of each cited sentence's content words found in its sources. A
  sentence below 0.6 is reported as weakly supported.
- `status`: `grounded` (citations and no issues), `partially_grounded` or `ungrounded` (no valid
  citation).

**Measured on the i7-9750H** (smoke corpus, Qwen3-4B-Instruct-2507 Q4_K_M, 4k context,
6 threads):

| Question | Answer (abridged) | Grounding | Prompt tokens (cached) | Prompt processing | Total |
|---|---|---|---|---|---|
| Which region grew fastest? | Asia-Pacific, 31 percent [1] | grounded | ~1,150 | ~18 s | 21.1 s (streamed; first token 18.9 s, sources 0.4 s) |
| How did revenue change compared with last year? | +18 percent [1] | grounded | 1,180 (179) | 17.5 s | 20.2 s |
| What drove the increase in operating expenses? | 120 hires, 1.2 M migration [1] | grounded | 1,145 (402) | 13.3 s | 32.1 s (first query: models loading) |
| How many engineers were there in 2025? | 290 [2][3] | grounded | 1,170 (1,169) | 0.14 s | 2.9 s (repeat: fully cached) |
| Who is the CEO of Northwind? | declined (not in documents) | — | 1,166 (167) | 19.7 s | 20.4 s |
| What is the capital of France? | refused by the evidence gate | — | no LLM call | — | 0.8 s |

Generation runs at 8–10 tokens/s, and answers are short (16–45 tokens, 2–6 s). **Prompt
processing is ~85% of the wait**, so the context budget is the main latency lever (about 18 s
per 1,000 tokens). Streaming makes the wait visible: sources arrive in under 0.5 s.

The engineers question was answered correctly from the headcount table, even though M4's
reranker ranked that table third. Six sources within the budget leave room for such ranking
errors.

### Known limitations (M5)

- **~20 s to the first token on this CPU** for a fresh question, almost all of it prompt
  processing. Smaller `context_tokens` or `max_sources` trade evidence for speed; M7 will measure
  the quality cost before defaults change.
- **Grounding checks are lexical heuristics.** They don't detect a paraphrased wrong claim whose
  words all occur in the source. An LLM-judge faithfulness metric belongs in M7 (offline: it
  doubles the LLM cost).
- **The 0.01 evidence threshold** is based on a handful of measured questions; M7 calibrates it.
- **No conversation memory yet.** Each question stands alone (M6).
- **One request at a time** on the LLM (`--parallel 1`, chosen for RAM). Concurrent questions
  queue at llama-server.
- Answers aren't stored yet; conversations and answer history arrive in M6.

## Conversations and follow-up questions (M6)

A conversation belongs to one knowledge base, and deleting the knowledge base deletes its
conversations. Each turn stores the user's question and the assistant's answer as messages. The
assistant message keeps a **snapshot of the whole answer**: sources with their text, scores,
grounding, verification and timings. History therefore stays verifiable after documents are
reprocessed or deleted.

```mermaid
flowchart LR
  Q[Follow-up question] --> D{History, and the question<br/>looks dependent?}
  D -- no --> S[Use as is]
  D -- yes --> W[LLM rewrite with the last<br/>2 exchanges → standalone question]
  S --> A[Answer pipeline (M5)<br/>retrieval + generation]
  W --> A
  A --> P[(Store question, standalone<br/>question and answer snapshot)]
```

**Follow-ups are rewritten, not answered with history in the prompt.** "What drove that growth?"
becomes "What drove the Asia-Pacific region's 31 percent year over year growth?". Retrieval and
answering then use that standalone question. The answer prompt stays the same small,
history-free prompt as in M5, and the rewrite is stored with the message, so you can see exactly
what was searched.

The rewrite is a full LLM call, so in `auto` mode (the default) it runs only when there is
history and the question looks dependent: a pronoun or reference word (it, that, those, …), a
follow-up opener (and…, what about…, why), or fewer than four words. `always` and `never` are
available per request.

**Concurrency and failures.**
- A turn stores the question and a *pending* answer before generation, and the final answer (or
  the error) afterwards.
- A second question while one is pending gets 409. A pending answer older than 3× the LLM
  timeout counts as abandoned.
- A client disconnecting mid-stream marks the answer failed (`cancelled`). Pending answers left
  by a shutdown are marked failed at startup.
  *Corrected in M9:* this held in the in-process tests but not under uvicorn. There a stopped
  stream was left `pending` and the LLM kept generating; see
  [Stopping a streamed answer](#stopping-a-streamed-answer-a-backend-fix).
- Failed turns are excluded from the history the rewriter sees. If the LLM is down before
  generation starts, nothing is stored and the API returns 503.

### Closing M5 gaps (found by re-reading the spec)

- **Refusal text:** the spec's sentence, verbatim, for every refusal.
- **Citations:** `[Source n]` as in the spec's example.
- **Prompt rule:** facts are now distinguished from assumptions.
- **Optional verification stage** (`verify: true`). The model checks its own answer in a
  continuation of the same chat (sources, question, answer, "is every claim supported?"), so
  llama-server's prompt cache covers almost all of it. Measured: 1,232 of 1,295 prompt tokens
  cached, 3.2 s. The verdict is `supported`, `unsupported` (with the claims) or `unclear`. If
  verification fails the answer is kept and a warning is added.
- **Per-request settings:** `temperature`, `max_answer_tokens`, `context_tokens` and
  `max_sources`.
- **Rerank comparison:** search hits report `pre_rerank_rank`, so results can be compared before
  and after reranking.

### Measured on the i7-9750H (smoke corpus, one conversation)

| Turn | Rewrite | Answer | Prompt (cached) | Time to first token | Total |
|---|---|---|---|---|---|
| Which region grew fastest? | none (no history) | Asia-Pacific, 31% [Source 1] | 1,193 (212) | 19.5 s | 38.2 s (includes the first-query model load: retrieval 15.7 s) |
| What drove that growth? (+ verify) | → "…the Asia-Pacific region's 31 percent year over year growth?" (3.9 s) | Singapore distribution centre opening [Source 1]; verified *supported* | 1,204 (1,183) | 0.9 s | 12.6 s |
| And how big was its share of total revenue? | → "…share of the Asia-Pacific region's revenue?" (3.0 s) | 20 percent [Source 1] | 1,198 (4) | 25.8 s | 32.0 s |

All three answers match the report. Rewrites took 1.2–3.9 s in separate runs.

**The rewrite call evicts the answer prompt's cache.** llama-server runs one slot
(`--parallel 1`, for RAM). After a rewrite, the next answer found only 4 of its tokens cached,
against ~200 normally (the shared system prompt), which costs ~4 s. I tested giving the rewrite
the answer's system prompt so the prefix stays cached: it saved the time, but the model then
failed to resolve "its share of total revenue" (it returned the question nearly unchanged), so
I rejected it. Fixes to evaluate in M8: llama-server's prompt-cache-to-RAM and cache-reuse
options, or a second slot with a smaller context.

> **Corrected in M8: not reproduced.** Replayed against the same llama-server build (b12977),
> the answer after a rewrite had its system prompt restored from llama-server's RAM prompt cache
> (`--cache-ram`, on by default). Through the app, two rewritten follow-ups had 277 and 228
> prompt tokens cached. A direct replay of answer → rewrite → answer had 570 of 584 tokens cached.
> The 4-token measurement above is not explained. No change was needed (see "Observability (M8)").

### API (M6)

| Method | Path | Purpose |
|---|---|---|
| POST | `/knowledge-bases/{id}/conversations` | Create (title optional; default: the first question) |
| GET | `/knowledge-bases/{id}/conversations` | List, most recently active first (`limit`, `offset`) |
| GET | `/conversations/{id}` | Conversation with all messages and answer snapshots |
| PATCH | `/conversations/{id}` | Rename |
| DELETE | `/conversations/{id}` | Delete with its messages |
| POST | `/conversations/{id}/messages` | Ask: JSON, or SSE with `stream: true` (`turn`, `sources`, `token`, `done`, `error`) |

### Known limitations (M6)

- **Rewrites add 1–4 s to follow-ups.** (The cache eviction reported here was not reproduced in
  M8.) The
  dependence heuristic is English-only and keyword-based. It misses implicit follow-ups such as
  "Per region?" with four or more words and no reference word; `rewrite: "always"` covers those.
- **Pronouns can be genuinely ambiguous.** With two prior turns, "its share" could mean the region
  or the distribution centre. The stored standalone question shows which reading was used.
- **The answer prompt doesn't see the history,** only the standalone question. Questions about
  the conversation itself ("summarise what you told me") aren't supported.
- **The verification verdict comes from the same 4B model** that wrote the answer: a useful
  second look, not an independent judge. M7 measures its agreement with judged answers.
- **No search or export of conversations yet.**

## Evaluation (M7)

The evaluation engine measures the **production pipeline**, not a copy of it. For each index
setup (chunking × embedding model × contextual headers) the runner builds the same service
container as the API, in an isolated work directory with its own SQLite database, embedded
Qdrant and uploads. It indexes the corpus through the normal upload path, then runs every
retrieval variant (mode × reranking) and answer variant (generation settings) against it.

```mermaid
flowchart LR
  C[Experiment config<br/>evaluation/configs/*.json] --> R[Runner]
  D[Dataset: questions,<br/>quotes, pages, key facts] --> R
  R --> E[Isolated environment<br/>per index setup]
  E --> V[Validate dataset:<br/>locate every quote,<br/>check page labels]
  V --> M1[Retrieval metrics<br/>per variant]
  V --> M2[Answers with the local LLM<br/>+ answer metrics]
  M1 --> O[results.json + report.md<br/>or an evaluation_runs row]
  M2 --> O
```

**Dataset.** [`evaluation/datasets/halvard.json`](../evaluation/datasets/halvard.json) has 43
questions over five documents written for this project, about a fictional company. The corpus is
built by [`scripts/build_eval_corpus.py`](../scripts/build_eval_corpus.py): a 4-page PDF
handbook, a DOCX annual report with tables, a Markdown manual, a text security policy and a
Markdown FAQ.
- 36 questions are answerable: facts, paraphrases, numbers, table lookups, error codes,
  two-document questions, and a policy "trap".
- 7 are unanswerable: 5 on-topic (dress code, the CEO, revenue for a year not reported, a price
  not given, a company car) and 2 off-topic.

Each answerable question has evidence quotes (verbatim, with physical pages for the PDF),
key facts and tags. A run first locates every quote exactly once in the extracted text and
checks its page labels, and stops with a list of problems if any do not match (ADR-015).

**Metrics.** All are deterministic except the LLM verification verdict.

| Kind | Metric | Definition |
|---|---|---|
| Retrieval | precision@k | relevant chunks in the top k ÷ k (relevant = overlaps a quote by ≥ half the shorter span) |
| | recall@k, hit@k | quotes covered (≥ 50%) by a top-k chunk ÷ quotes; any covered |
| | MRR | 1 / rank of the first relevant chunk |
| | nDCG@k | binary gain, each quote credited once at its first covering rank |
| | page recall@k, document recall@k | labelled (document, page) pairs / documents in the top k |
| Answers | accuracy, key-fact recall | answered with every key fact present (numbers as whole numbers) |
| | refusal accuracy | answered iff answerable; false refusals; refusal reasons |
| | citation precision / recall | cited sources that are relevant / quotes covered by cited sources (faithfulness of attribution) |
| | context precision / recall | the same over every source given to the model (context relevance) |
| | grounding agreement | the M5 grounding check's verdict cross-tabulated with correctness |
| | answer relevance | cosine of question and answer embeddings: a proxy only |
| | **verification (LLM-based)** | the same 4B model judging its own answer; reported as agreement with correctness |
| Cost | latency p50/p95, first token, prompt tokens | measured per question |

**Running.**
- CLI: `uv run python ../scripts/run_evaluation.py ../evaluation/configs/<preset>.json` writes
  `evaluation/reports/<name>/report.md` and `results.json` (every question's ranking, answer
  and metrics).
- API: `POST /evaluations` with a preset or an inline config. Runs are queued in the
  `evaluation_runs` table and executed one at a time on a background thread, with progress,
  cancellation, the JSON result and the Markdown report. A run left `running` by a restart is
  marked failed at startup.
- Dataset and corpus paths must stay inside `evaluation/`.

### Results (i7-9750H; reports in `evaluation/reports/`)

**Retrieval** ([full report](../evaluation/reports/retrieval/report.md), 36 variants, 445 s).
Selected rows, over 36 answerable questions:

| Variant | Chunks | P@1 | R@5 | MRR | p50 latency |
|---|---|---|---|---|---|
| structure/256, dense | 26 | 0.917 | 0.944 | 0.929 | 24 ms |
| structure/256, keyword | 26 | 0.944 | 1.000 | 0.968 | 4 ms |
| structure/256, hybrid | 26 | 0.917 | 0.972 | 0.944 | 26 ms |
| **structure/256, hybrid + rerank (default)** | 26 | 0.944 | 0.972 | 0.958 | 781 ms |
| structure/128, hybrid + rerank | 29 | 0.944 | 0.972 | 0.958 | 389 ms |
| recursive/256, dense | 9 | 0.778 | 1.000 | 0.877 | 21 ms |
| recursive/256, dense + rerank | 9 | 0.917 | 1.000 | 0.958 | 502 ms |
| semantic/256, dense | 19 | 0.806 | 0.944 | 0.873 | 21 ms |
| semantic/256, hybrid + rerank | 19 | 0.972 | 0.972 | 0.976 | 782 ms |

What the numbers support:
- **Reranking helps dense retrieval the most** where chunks are large or mixed: P@1 rose from
  0.778 to 0.917 for recursive chunks and from 0.806 to 0.972 for semantic chunks. On
  structure chunks it adds one question (0.917 → 0.944).
- **Keyword search alone is as good as anything here** (P@1 0.944, R@5 1.000 at 4 ms). This is
  the expected bias of a dataset whose questions were written by the corpus author. Hybrid
  without reranking was one question *worse* than keyword alone, so fusion without the
  reranker isn't free.
- **The corpus is too small to rank chunking strategies.** Fixed and recursive chunking at 256
  tokens produce only 9 chunks for 5 documents, so the top 5 is over half the corpus and R@5
  saturates. Larger chunks also "cover" quotes more easily. The P@1 differences between
  strategies with reranking (0.917–0.972) are 0–2 questions. The default (structure, 256) is
  kept; nothing measured here justifies a change.
- **One real failure:** q36 ("How many vacation days do contractors get?"). The answer is the
  handbook's scope sentence ("Contractors are covered by their individual agreements…"). Every
  structure-chunking variant with reranking ranks the leave sections above it, and it isn't in
  the top 10 at all (MRR 0). Big fixed/recursive chunks contain it by accident.
- **Reranking costs 0.3–1.0 s per query** on this CPU, roughly proportional to chunk length
  (389 ms for 128-token chunks, ~780 ms for 256). Dense search costs ~20 ms and BM25 2–5 ms.
  Latencies are from single runs.

**Contextual headers** ([report](../evaluation/reports/contextual-headers/report.md)). With the
title and section path prepended, dense P@1 was 0.917 against 0.889 without, and MRR 0.929
against 0.913. That is one question: consistent with the M3 rationale, but within noise. Kept on.

**Evidence-gate calibration.** Best rerank score per question, structure/256 hybrid + rerank:
- Answerable questions scored at least **0.0065** (q28, a paraphrase: "How often do I have to
  change my password?").
- Off-topic questions scored at most **0.0003**.
- On-topic unanswerable questions scored **0.81–0.99**. The documents discuss the company, its
  people and its revenue, just not the asked fact.

The old threshold (0.01, M5) would have refused q28 without asking the model. **It is now
0.003**, which passes 36/36 answerable questions and blocks 3/7 unanswerable ones (the
off-topic ones and the company-car question). The gate can't catch on-topic unanswerable
questions at any threshold that keeps answerable ones. Those depend on the model's NOT_FOUND
rule, measured below.

**Answers** ([report](../evaluation/reports/answers/report.md), Qwen3-4B-Instruct-2507 Q4_K_M,
43 questions × 3 variants, 28 min):

| Variant | Accuracy | False refusals | Unanswerable refused | Citation P / R | Context P / R | First token p50 | Total p50 | Prompt tokens |
|---|---|---|---|---|---|---|---|---|
| default (hybrid + rerank, 1,000-token budget) + verification | 34/36 | 1/36 | 7/7 | 1.00 / 1.00 | 0.17 / 0.97 | 11.0 s | 16.6 s | 840 |
| no reranking | 34/36 | 1/36 | 7/7 | 1.00 / 1.00 | 0.18 / 1.00 | 10.5 s | 13.2 s | 855 |
| 500-token context budget | 34/36 | 1/36 | 7/7 | 1.00 / 1.00 | 0.23 / 0.97 | 7.3 s | 10.7 s | 693 |

What the numbers support:
- **Every unanswerable question was refused in every variant.** With reranking, the 3 off-topic
  or company-car questions were stopped by the evidence gate without an LLM call, and the model
  declined the 4 on-topic ones (NOT_FOUND). Without reranking the gate is off and the model
  declined all 7.
- **Every citation pointed at evidence** (citation precision 1.00), and the cited sources
  covered every labelled quote for answered questions (citation recall 1.00).
- **The same two questions missed in all variants:**
  - q33: incomplete, not wrong. The model gave the 6% pension contribution but left out the
    additional 3% matching from the same sentence.
  - q36 (contractors' vacation): the model refused. The scope sentence that answers it is never
    retrieved (see above), so declining was the faithful response to the evidence it had.
- **A 500-token budget cost no accuracy here and saved 3.7 s to first token** (693 vs 840 prompt
  tokens; the ~250-token system prompt is fixed). The questions need one or two sources. The
  1,000-token default stays for multi-part questions, but this is the cheapest latency lever
  measured.
- **Reranking didn't change answer accuracy on this dataset.** The model coped with fused
  results. What reranking buys is the evidence gate: 3 of 7 refusals without an LLM call. Its cost
  shows in time to first token, 11.0 s against 10.5 s. The default's total includes the
  verification pass, so totals aren't comparable across rows.
- **Grounding heuristics vs correctness (default variant):** 31 answers grounded (30 correct, 1
  incomplete: q33), 4 partially grounded (all 4 correct). A diagnostic re-run showed the 4 flags
  are false alarms:
  - two answers had one citation closing a two-sentence passage;
  - one restated the question's own number;
  - one paraphrased the source below the 0.6 word-overlap threshold.

  The heuristics flag style, not errors, about 11% of the time, and they can't detect omissions.
- **LLM verification (same model, self-assessment):** *supported* for all 35 answered questions,
  including the incomplete q33. It agreed with correctness on 34/35 but never disagreed with the
  model's own answer, so on this dataset it gives no signal. It checks support, not
  completeness, and it is the same model. Kept optional and off by default.

### API (M7)

| Method | Path | Purpose |
|---|---|---|
| GET | `/evaluation/datasets` | Datasets in `evaluation/datasets` with question counts |
| GET | `/evaluation/presets` | Experiment presets in `evaluation/configs` |
| POST | `/evaluations` | Queue a run: `{"preset": "retrieval.json"}` or `{"config": {...}}` → 202 |
| GET | `/evaluations` | Runs, newest first, with status and progress |
| GET | `/evaluations/{id}` | Run with its configuration and full JSON result |
| GET | `/evaluations/{id}/report` | Markdown report (409 until completed) |
| POST | `/evaluations/{id}/cancel` | Cancel a queued run, or stop a running one at its next step |
| DELETE | `/evaluations/{id}` | Delete a finished run (409 while running) |

### Known limitations (M7)

- **Small, self-written dataset.** 36 answerable questions (one question = 2.8 points) and a
  26-chunk corpus: R@5 saturates, and chunking strategies can't be separated. The questions
  reuse the documents' vocabulary, which flatters keyword search. A larger corpus, with
  questions written by someone who hasn't read the documents, would sharpen every comparison.
- **Single runs.** Latencies come from one run each, and answers use temperature 0.1. No
  variance across repeated runs was measured.
- **Only one embedding model was compared.** The framework supports others (`embedding_model`
  in an index setup); a second model has not been downloaded.
- **Key-fact matching** can miss correct paraphrases ("a quarter" for 25%). Answer relevance is
  an embedding proxy, not a judgment.
- **Grounding heuristics** produce false alarms on citation style (see above). A citation that
  closes a passage could be allowed to cover the sentences before it.
- **An answer evaluation occupies llama-server** for its whole run (one slot), so interactive
  questions wait.

## Observability (M8)

Every answer, conversation turn, search and processed document leaves a **trace**: one row in
the `traces` table, with:
- stage durations in pipeline order;
- counts (candidates, retrieved chunks, sources, context tokens, pages, chunks);
- tokens and llama-server throughput;
- the models and generation settings used;
- the outcome, the error if any, and the request id.

The same request id is on every log line of the request and in the `X-Request-ID` response
header, so a slow trace leads straight to its logs.

```mermaid
flowchart LR
  R[Request<br/>X-Request-ID] --> T[TraceBuilder<br/>started by the service]
  T -->|stages + attributes| P[Pipeline: rewrite → retrieval<br/>→ context → LLM → verification]
  P -->|finish once: answered, refused,<br/>failed or cancelled| DB[(traces)]
  DB --> API[/observability: traces,<br/>summary, config/]
  API --> UI[Performance dashboard (M9–M10)]
```

| Trace kind | Stages (ms) | Attributes |
|---|---|---|
| `answer`, `conversation_turn` | `rewrite`, `retrieval` (`.embed_query`, `.dense_search`, `.keyword_search`, `.resolve`, `.rerank`), `context`, `time_to_first_token`, `generation` (`.prompt`, `.decode` as measured by llama-server), `verification` | question, mode, candidates, retrieved chunks, sources, context tokens, top rerank score, refusal reason, grounding, citations, verification, tokens (prompt, cached, completion, prompt and decode tokens/s), models (LLM, embedding, reranker), generation config; turns also have the rewrite and history length |
| `search` | the retrieval stages | query, mode, candidates, retrieved chunks, top rerank score, models |
| `document` | `extract`, `chunk`, `embed`, `index` | format, size, pages, chunks, embedding-cache hits and misses, chunking config, embedding model |

**Design choices** (ADR-016):
- **Services record their own traces through an injected `Tracer`,** with a no-op default.
  Retrieval inside an answer is part of the answer's trace, and a conversation turn is one
  trace, not a turn plus an answer.
- **A trace is written exactly once,** including when the operation fails (with the error code),
  is refused, or is cancelled because the client disconnected mid-stream. (Under uvicorn the
  cancelled case was only recorded when the abandoned stream was garbage-collected, until the
  M9 fix.)
- **A failure to store a trace is logged and never fails the request.**
- **The database keeps the newest 20,000 traces,** pruned every 100 writes
  (`RAG_OBSERVABILITY__MAX_TRACES`). Questions are stored truncated to 300 characters
  (`RAG_OBSERVABILITY__STORE_QUESTIONS=false` turns that off).
- **Evaluation runs trace into their own isolated databases,** so experiments don't pollute the
  dashboard.

**Dashboard API.** `GET /observability/summary?kind=answer&hours=24` returns:
- the count, statuses and error rate;
- latency distributions (count, mean, p50, p95, max) for the total and every stage;
- distributions of tokens, throughput and counts;
- the prompt-cache hit ratio;
- a time series (bucket size chosen for the window: 1 minute to 1 day);
- the five slowest traces.

Latency figures cover completed operations; failed and cancelled ones count toward the error
rate. `GET /observability/config` returns the active configuration:
- llama-server's model, context size, slots and build, read live from its `/props`;
- the embedding and reranker models;
- the retrieval, generation, chunking and conversation settings;
- runtime facts (Python, OS, CPUs, peak RSS, uptime).

### Measured through the app (i7-9750H, halvard corpus, 2026-12-17)

One in-process run with the real models: 5 documents, 3 questions, a 3-turn conversation and 2
searches. The prompt cache was warm for the 3 questions, which had been asked in an earlier,
aborted run of the same script.

| Trace | Total | Breakdown |
|---|---|---|
| DOCX, 5 chunks (first document) | 14.2 s | embed 13.96 s: **includes loading the embedding model** (first use) |
| PDF, 4 pages, 11 chunks | 1.03 s | extract 760 ms, embed 246 ms |
| Markdown / text, 1–6 chunks | 60–251 ms | mostly embedding |
| Search, hybrid + rerank | 623–689 ms | rerank 605–666 ms; embed query 12–16 ms; dense, keyword and resolve ≤ 3 ms each |
| Answer, prompt cache warm | 3.8–5.2 s | first token 0.26–0.30 s (843 of 844 prompt tokens cached); decode 8.9 tok/s |
| Refused by the evidence gate | 0.85 s | retrieval only, no LLM call |
| Conversation turn, rewritten follow-up | 11.8–12.1 s | rewrite 2.1–2.9 s; 228–277 of 683–868 prompt tokens cached; prompt 55–57 tok/s (~18 ms/token, as in M0); first token 8.1–10.7 s |

What the traces show:
- **Prompt processing is the bottleneck.** Decoding runs at 8.9–12 tok/s, and the reranker is
  the main retrieval cost (~0.6 s). Everything else in retrieval takes milliseconds. Answer
  latency is set by uncached prompt tokens: about 18 ms each.
- **The first request after startup pays for model loading.** A trace can't separate the load
  from the stage it happens in; the first `embed` and `rerank` stages carry it.
- **Rewrites don't evict the shared prefix on this build** (corrected M6 claim). In a direct
  replay of answer → rewrite → answer, the second answer had 570 of 584 tokens cached; with
  different sources, the 216-token system prompt was still cached. llama-server's RAM prompt
  cache (`--cache-ram`, default 8 GiB, used only as needed) restores it. No second slot was
  needed, so `--parallel 1` stays.

### API (M8)

| Method | Path | Purpose |
|---|---|---|
| GET | `/observability/traces` | Traces, newest first: filter by `kind`, `status`, `knowledge_base_id`, `min_total_ms`; `limit`, `offset` |
| GET | `/observability/traces/{id}` | One trace |
| GET | `/observability/summary` | Dashboard aggregates for one `kind` over the last `hours` |
| GET | `/observability/config` | Active models, settings and runtime |

### Known limitations (M8)

- **No Prometheus/OpenTelemetry export.** Traces live in the application database and are read
  through the API, which suits a single-user local app. A `/metrics` endpoint or an OTLP
  exporter could be added behind the same `Tracer` interface.
- **Aggregates are computed in Python** over the traces in the window, bounded by the 20,000
  retained. That's fine at this scale; a large deployment would pre-aggregate.
- **Stages are durations, not a span tree with start offsets,** so overlapping work can't be
  drawn as a waterfall. The pipeline is sequential, so durations in order describe it.
- **Model loading on first use** is counted inside the first stage that needs the model.
- **Peak RSS covers the API process only.** llama-server's memory isn't reported (its `/props`
  doesn't expose it).

## Web app (M9)

A React single-page app in `frontend/` covering the spec's main workspace: knowledge bases,
document upload and processing status, a knowledge-base selector, chat with streaming answers,
inline citations and a source inspection panel. The evaluation workspace, performance
dashboard and settings were added in [M10](#web-app-evaluation-comparisons-performance-and-settings-m10).

```mermaid
flowchart LR
  subgraph Browser
    R[Routes<br/>/knowledge-bases · /kb/:id/documents · /kb/:id/chat/:conversation] --> Q[TanStack Query<br/>server state, polling]
    R --> S[Turn stream<br/>fetch + SSE reader]
  end
  Q -->|JSON| API[FastAPI /api/v1]
  S -->|POST … stream: true<br/>turn · sources · token · done/error| API
  T[openapi.json → schema.d.ts] -.types.-> Q & S
```

**Stack.** React 19, TypeScript (strict), Vite, Tailwind CSS 4, TanStack Query and React Router.
lucide-react provides the icons. Tests use Vitest and Testing Library. TypeScript is pinned to
5.9 because typescript-eslint and openapi-typescript don't support TypeScript 6 or 7 yet.

**Design choices.**
- **The API's types are generated, not hand-written.** `scripts/export_openapi.py` writes the
  OpenAPI document, and `npm run api:types` turns it into `src/api/schema.d.ts`. The test
  fixtures are typed against it, so a backend schema change breaks the frontend build or its
  tests. CI also fails if the committed `openapi.json` is out of date.
- **Server state lives in TanStack Query.** Mutations invalidate the lists they change. The
  documents list polls every 1.5 s while anything is queued or processing, then stops.
- **Streaming uses `fetch` plus a small SSE parser** (`src/api/sse.ts`), because `EventSource`
  can't POST. The parser handles events split across network chunks, CRLF line endings, and
  multi-byte characters split between chunks.
- **The streaming turn sits above the routes** (`TurnStreamProvider`). The first question of a
  new conversation creates it, moves to its URL, and keeps streaming. Once the turn has
  finished, the stored record replaces the live copy, so what you see is what a reload shows.
- **One question at a time across the app,** matching llama-server's single slot
  (ADR-014). While one conversation answers, the question box elsewhere is disabled and says
  why, with a link to the answering conversation.
- **Citations are buttons.** `[Source n]`, `[Sources 1, 2]` and `[1]` (the forms the
  grounding check accepts) select the source in the panel. A citation to a source that doesn't
  exist is shown struck through and disabled.
- **The source panel** shows the file, page, section path, the cross-encoder score and the
  chunk text. Cited sources are marked, and sources given to the model but not cited are
  labelled. Until the answer completes, no source is labelled as cited or uncited.
- **The answer shows the backend's checks:** grounding status, invalid citations, numbers not
  found in the cited sources, uncited sentences, the verification verdict, a cut-off warning,
  and the stage timings. Refusals explain which gate refused (no results, weak evidence, or the
  model declined).
- **Responsive.** Below 768 px the sidebar becomes a slide-in menu. Below 1024 px the source
  panel becomes a drawer that a citation opens, and the documents table drops two minor
  columns.
- **Answers are rendered as plain text** with paragraphs kept, not as Markdown. This keeps
  model output from injecting markup and keeps citation parsing simple. Lists the model writes
  with `-` still read as lists.

### Stopping a streamed answer: a backend fix

Checking Stop in the browser against the real backend showed that the M6 claim above didn't
hold under uvicorn. The in-process TestClient couldn't show it.
- uvicorn reports ASGI spec 2.3, so Starlette watches for the disconnect and cancels the
  streaming task. It then **abandons the sync generator without closing it**. The generator's
  `finally` blocks only ran when the garbage collector found it. In practice that happened at
  server shutdown: a stopped turn stayed `pending` for minutes and wasn't traced. In the case
  observed through the Vite proxy, generation also ran to the end.
- **Fix:** `app/api/streaming.py` adds `EventStreamResponse`, which closes the generator in a
  shielded `finally` as soon as the response ends, however it ends. The stream generators also
  close the answer generator they wrap. Closing propagates to the LLM client's
  `with client.stream(...)`, so llama-server stops generating.
- **Trace fix:** a stream closed after its `done` event is recorded with the answer's status,
  not `cancelled`.
- **Tests:** `tests/integration/test_stream_disconnect.py` starts uvicorn on a free port with a
  slow fake LLM, reads to the first token, and drops the connection. It checks that the LLM
  stream is closed, the turn is stored as `cancelled`, the trace says `cancelled`, and the
  conversation is usable straight away. Both disconnect tests fail with the fix disabled.
- **Measured live** (real model, through the Vite proxy): the turn was stored as `cancelled`
  165 ms after Stop was clicked.
- **Remaining limit:** a disconnect is only acted on at the next event. During a long prompt,
  before the first token, cleanup waits for that token (up to ~30 s on this machine for a
  1,000-token uncached prompt).

### Checked in the browser (i7-9750H, real models, halvard corpus, 2026-12-17)

- **Knowledge base and upload.**
  - Created a knowledge base and uploaded the five corpus files in one drop. All five showed
    queued, then processing, then ready, without a reload.
  - The PDF took 18.1 s, including loading the embedding model. The other files took
    76–418 ms.
  - A `.png` was rejected with its reason.
- **Questions and answers.**
  - "How long is paid parental leave…" was answered correctly (26 and 8 weeks), cited
    `[Source 1]`, and graded grounded. Clicking the citation opened the handbook passage on
    page 2.
  - With a cold prompt cache the first token took 15.8 s.
- **Follow-up.**
  - "Can it be split into separate blocks?" was rewritten and shown under "Searched for:".
  - The rewrite added "for primary and secondary caregivers", and the model hedged although
    the source answers it. The grounding check marked it partially grounded (two uncited
    sentences). This is a rewrite and model quality issue, visible rather than hidden.
- **Refusal.** "Who is the CEO?" was refused, with the model's reason, in 1.2 s with the prompt
  cached.
- **Persistence and Stop.** A page reload reproduced every turn from storage. Stop kept the
  partial text in view, and the server recorded the turn as `cancelled`.
- **Narrow screens.** Phone width (375 px) and tablet width (768 px): the menu, the source
  drawer opened from a citation, and the documents table.

### Running it

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173, proxies /api to http://127.0.0.1:8000
npm run check        # typecheck, lint, format check, tests
npm run build        # production bundle in dist/
npm run api:types    # regenerate src/api/schema.d.ts after an API change
```

Node.js 22.12+ or 24 is required (Vite 8, Vitest 5). `VITE_API_TARGET` points the dev proxy at another backend address. `VITE_API_BASE` sets the API
base path for a build served elsewhere.

### Known limitations (M9)

- **No production serving yet.** The app runs on the Vite dev server, or as a static `dist/`
  that needs a server proxying `/api`. M11 added that container (nginx) and its Compose service.
- **A cancelled answer's partial text isn't stored.** The UI keeps it in view until reload;
  after that the turn shows only "Stopped before the answer finished".
- **No Markdown rendering** in answers (deliberate, see above). Tables or code in an answer
  appear as plain text.
- **The source panel shows the chunk, not the page around it.** Viewing the full page or
  document (`/documents/{id}/pages` exists) is not built yet.
- **The document list is not paginated.** That's fine for tens of documents, and the API
  returns them all.
- ~~Chunking settings, search with before/after reranking comparison, evaluation and the
  dashboard are API-only.~~ Added in M10.

## Web app: evaluation, comparisons, performance and settings (M10)

M10 adds the rest of the spec's interface. It puts the backends from M2, M4, M7 and M8 in the
browser: the evaluation workspace (§7), the comparisons of chunking strategies (§B) and of
results before and after reranking (§E), and the performance dashboard (§6).

| Page | Route | What it shows | API |
|---|---|---|---|
| Evaluation | `/evaluation` | Start a preset (defaults to `smoke`), runs with live progress, cancel, delete | `/evaluations`, `/evaluation/presets`, `/evaluation/datasets` |
| Evaluation run | `/evaluation/:id` | Retrieval metrics pivoted index setup × retrieval method (any metric, any k), before/after reranking, search latency, evidence-gate calibration, generation metrics per answer variant, per-question ranking and answer detail, report download | `/evaluations/{id}`, `/evaluations/{id}/report` |
| Search | `/kb/:id/search` | One query ranked by fusion alone and by the cross-encoder, side by side: each hit's movement (▲/▼, dropped, entered from rank n), component scores (rerank, RRF, dense, BM25), stage timings | `POST /knowledge-bases/{id}/search` twice |
| Chunking | `/kb/:id/chunking` | Up to six configurations on one processed document: chunk count, size distribution, coverage, redundancy, boundary quality, mixed sections, time; chunk preview; apply one to the knowledge base and reprocess | `/documents/{id}/chunking/compare` and `/preview`, `PATCH /knowledge-bases/{id}`, `/reprocess` |
| Performance | `/performance` | By request type, window and knowledge base: request count, error rate, latency p50/p95, prompt-cache hits, latency and request time series, per-stage percentiles, token and throughput distributions, recent requests with their stages and attributes | `/observability/summary`, `/observability/traces` |
| Settings | `/settings` | Effective server configuration with the environment variable for each setting, and whether llama-server is reachable (model, context, slots, build) | `/observability/config` |

The sidebar keeps the spec's sections. The knowledge-base tools (Chat, Documents, Search,
Chunking) are at the top. Evaluation, Performance and Settings sit at the bottom, because
they are not tied to one knowledge base.

### Design notes

- **Comparison before decoration.** Results that are compared across variants are tables
  with the best value in bold. Pictures are kept for shapes, where a chart says more than a
  table: latency over time, request volume, relative stage cost.
- **Charts are small SVG components, not a library** ([ADR-018](decisions.md)):
  - a line chart with a crosshair, keyboard stepping and a tooltip listing every series;
  - a column chart with whole-number steps on count axes;
  - a bar list.
- **Chart rules, applied throughout:**
  - every chart has a "Show table" view, so no value is reachable only by hovering;
  - one y-axis per chart;
  - the two series colours were checked with a colour-vision-deficiency validator. Orange
    is under 3:1 contrast on white, which is why end labels and the table view are always
    present;
  - text stays in text colours, never the series colour.
- **Honest scales.** On the dashboard, the stage bars share one scale: the largest p50 on
  screen. Reranking runs on only some searches, so its p50 can exceed the overall p50. A
  bar scaled to the total would have been clipped. The table says stages overlap and do not
  sum to the total.
- **Evaluation results are typed by hand** (`src/api/evaluation.ts`). The API stores the
  run's `results.json` as an untyped object. The tests parse the real result files in
  `evaluation/reports/`, so a format change shows up as a failing test.
- **Backend change.** Retrieval records in `results.json` now carry the question text
  (`question`), so per-question rows read as questions rather than ids. Older result files
  lack it and the UI falls back to the tags. The integration test checks the field.

### Checked in the browser (i7-9750H, real models, halvard corpus, 2026-12-17)

The backend ran on a fresh database with the 5-document halvard corpus and llama-server
(Qwen3-4B Q4_K_M, 4096 context). Every number below was read off the pages.

- **Evaluation:** the smoke preset started from the UI and showed progress through indexing
  and each answer. It finished in 1 min 28 s.
  - Recall@5 was 97.2% with and without reranking. MRR was 0.940 → 0.958 in the committed
    run; the live run showed the same recall.
  - Median search latency rose from 26 ms to 875 ms with reranking.
  - "Only misses" narrowed the 43 questions to q13, q20 and q36, the three answerable
    questions whose first result was not relevant.
- **Search:** "How much parental leave do employees get?" kept the same top result after
  reranking.
  - 7 of the 10 results appeared in both lists.
  - Two FAQ chunks dropped out of the top 10, and an expenses chunk entered from rank 17.
  - Reranking took 1.23 s, while an evaluation run was using the CPU at the same time.
- **Chunking:** annual_report_2025.docx is 320 tokens.

  | Configuration | Chunks | Median size (tokens) | Redundancy |
  |---|---|---|---|
  | structure 256 | 5 | 66 | 0% |
  | recursive 256+32 | 2 | 175 | 9.1% |
  | fixed 256+32 | 2 | 176 | 10.0% |
  | semantic 256 | 4 | 75 | 0% |

- **Performance:** four conversation turns (three answered, one refused):
  - latency p50 7.83 s, p95 14.5 s;
  - first token p50 6.68 s;
  - prompt-cache hits 53%.

  The refused question ("Who is the CEO of Apple?") took 681 ms, of which reranking was 652 ms.

The browser check found these problems, all fixed before the tests were written:

- **Evaluation page:**
  - the default preset was the slowest one (`answers`, about half an hour);
  - question detail showed rerank movement on variants that don't rerank;
  - the 43 questions buried the misses (hence the filter);
  - the run summary came after the long per-question lists.
- **Search page:** result text was not clamped, because a `block` class overrode `line-clamp`.
- **Chunking page:** the table's action buttons sat off-screen on narrow windows.
- **Performance page:**
  - a stage bar was clipped at 100% of the total;
  - sub-stages were sorted alphabetically instead of in pipeline order;
  - the count axis skipped 2 (it showed 0, 1, 3, 4, 5);
  - the prompt-cache tile showed on searches, where it means nothing;
  - throughput values were labelled as sizes;
  - the chart tooltip covered the end labels.
- **Phone width:**
  - charts overflowed: as grid items they grew to the SVG's initial width, and the
    ResizeObserver then measured that;
  - the page header squeezed its description.
- **Accessibility:** two controls on the dashboard were both named "Knowledge base".

### Known limitations (M10)

- **Evaluation runs only from presets.** The UI can't compose a custom experiment matrix. The
  API accepts one (`POST /evaluations` with `config`), and the presets cover the spec's
  comparisons.
- **One run at a time.** This is enforced by the UI and matches the backend's single worker.
  A run stops when the server restarts.
- **The search comparison makes two requests.** That doubles the work, and the two timings
  can differ slightly from a single reranked search. One request can't show the fused
  ranking's own top k, because hits outside the reranked window would be missing.
- **Settings are read-only.** The server configuration comes from environment variables at
  start-up. Only chunking can be changed per knowledge base, from the Chunking page.
- **No dark mode.** The app is light-only. The chart colours are validated for light
  backgrounds only.
- **Bundle size:** the JS bundle is 422 KB (127 KB gzipped) with every page in it.
  M11 split the analysis pages into lazy-loaded chunks (main bundle 352 KB, 110 KB gzipped).

## Hardening and presentation (M11)

M11 re-checked the system against spec §10 (security and reliability) and §12 (README), and
closed the gaps found. The full review, with the threat model and measurements, is in
[security.md](security.md).

### What changed

- **Rate limiting** (`app/core/rate_limit.py`). A plain ASGI middleware with one token bucket
  per client and tier, and no new dependency:
  - `llm`, 20/min: `/ask` and conversation turns;
  - `compute`, 60/min: search, uploads, reprocessing, chunking previews, starting evaluations;
  - `default`, 600/min: everything else. Health checks are exempt.

  It sits inside the CORS and request-context middleware, so a 429 still carries CORS headers,
  the request id and the standard error body, plus `Retry-After`. Behind the Compose nginx the
  client is identified by `X-Forwarded-For`, which nginx overwrites, so clients can't forge it.
- **Prompt-injection defences** (`app/services/generation/`):
  - each source is framed as `<source> [Source n] … </source>`;
  - a new first system rule says source text is untrusted information, never instructions;
  - text imitating the frame is defused;
  - a pattern filter removes instruction-like sentences and forged source blocks from the
    prompt only, never from the stored document.

  Answers report `instructions_removed_from_sources` when the filter fired, and the UI shows it
  in words.
- **Model loading** passes `trust_remote_code=False` and `local_files_only=True`; the Docker
  image sets `HF_HUB_OFFLINE=1`.
- **`X-Content-Type-Options: nosniff`** on every API response.
- **Frontend container**: Node build, then `nginx-unprivileged` serving the build. nginx
  proxies `/api` with buffering off so answers stream, sets a CSP and security headers, and
  caches hashed assets for a year.
- **Docker Compose**: web app, backend, Qdrant, plus an optional `llm` profile with the official
  llama.cpp server image (`server-b12973`, the published build closest to the native b12977).
  Only the web port is published, on `127.0.0.1`. Models and evaluation data are mounted
  read-only.
- **CI**:
  - a dependency audit job (pip-audit on the locked runtime dependencies, npm audit);
  - the docker job builds both images, validates the Compose file, and smoke-tests the
    running stack (health, a write through the proxy, client-side routing, CSP header).
- **Code splitting**: search, chunking, evaluation, performance and settings pages load on
  first visit. Main bundle: 421.6 → 351.9 KB (126.8 → 110.2 KB gzipped).
- **Answer warnings** are shown as sentences instead of codes.
- **README** rewritten around the spec's 13 sections, with Mermaid diagrams, real screenshots
  and measured results only.

### Measured (i7-9750H, real models, 2026-12-17)

- **Prompt-injection probe** (`scripts/probe_prompt_injection.py`, five planted attacks
  through the public API):
  - original prompt: 3/5;
  - framing and the untrusted-text rule: 3/5, but no more citations of a forged source;
  - with the filter: 5/5.

  The filter removed nothing from the 26 chunks of the evaluation corpus.
- **Answer quality is unchanged by the new prompt.** Over 43 questions × 3 variants: accuracy
  34/36, false refusals 1/36, unanswerable refused 7/7, citation precision and recall 1.00, as
  before. The prompt grew by about 100 tokens (840 → 940 for the default variant).
  `evaluation/reports/answers/` now holds this M11 run (32 min, machine otherwise idle):
  first-token p50 was 7.6 s, 16.3 s and 7.0 s for the three variants, against 11.0 s, 10.5 s
  and 7.3 s in the M7 run above. The no-reranking variant's path didn't change, so these
  single-run latencies vary by up to ~50% between runs on this laptop. Read them as rough
  sizes, not as differences between variants.
- **Rate limiter, live:** a burst of 900 parallel requests over 4.1 s got 240 × 200 and
  660 × 429. A 429 carries `Retry-After`, the request id and the error body.
- **End to end in the browser:** every page loads with no console errors, including the
  lazy-loaded ones. The README screenshots were captured from that session with headless
  Chrome.

### Docker, built and run on the i7-9750H (Docker Desktop 29.5, 8 GB VM)

- **Images:** backend 2.36 GB (CPU-only torch 2.15.0, non-root uid 10001), web 82 MB. The first
  backend build was 4.03 GB because uv's download cache (1.3 GB) was baked into the layer; a
  BuildKit cache mount now keeps it out. First build ~6 min.
- **Smoke test** (the CI steps): all three containers healthy; `/healthz`, API health through
  the proxy, a write, client-side routing and the CSP header all pass.
- **End to end through nginx**, with llama-server native on the host:
  - 5 corpus documents ingested in 25 s (26 chunks);
  - a streamed answer delivered the sources at 2.8 s and its tokens one by one, so SSE passes
    through unbuffered;
  - an off-topic question was refused in 2.4 s.
- **Latency is worse than native.** Warm answers took 18–32 s against ~11–14 s native:
  - reranking takes 1.27 s in the container against ~0.8 s natively;
  - llama-server, though native, processed prompts at ~35 tokens/s while the Docker VM ran,
    against ~55 natively;
  - container memory: backend 746 MB, Qdrant 239 MB, nginx 17 MB.
- **Two bugs found and fixed by running it:**
  - `.env` (copied from `.env.example` for native runs) overrode the Compose LLM URL with
    `127.0.0.1`, which inside a container is the container itself. Compose now reads a separate
    `DOCKER_LLM_URL`.
  - `.env`'s `RAG_LOG_JSON=false` overrode the image's JSON logging; Compose now sets it
    explicitly.

### Known limitations (M11)

- **No authentication**: the main gap for anything beyond local use (see security.md).
- **Rate limits are per process and in memory.**
- **The injection filter is pattern-based.** Rephrased or non-English instructions get
  through, and a 4B model then follows some of them.
- **Two dependencies are held back**: torch 2.2.2 (Intel-Mac only) and transformers 4.57.6.
  They carry advisories that the review judged unreachable here; CI ignores exactly those IDs.
- **Docker on macOS** needs Docker Desktop to have access to the folder holding the repository.
  Under `~/Desktop` or `~/Documents`, macOS blocks the `./models` and `./evaluation` mounts
  until it's granted in System Settings → Privacy & Security → Files and Folders.
- **Docker is slower on a Mac** (measured below): keep it for Linux hosts or for trying the
  stack; the native setup is the measured one.

