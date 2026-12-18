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

## ADR-009: Chunk sizes in embedding-model tokens; structure-aware default

**Context.** Chunk size limits matter because the embedder truncates at 512 tokens, and
retrieval quality depends on chunks being coherent and citable. Character or word counts only
approximate tokens (bge's WordPiece splits numbers, symbols and rare words).

**Decision.**
- Measure sizes with the embedding model's own `tokenizer.json` (Hugging Face `tokenizers`,
  without truncation), and keep a hard `max_chunk_size` (480) below the model limit.
- Strategies return cut points only. One shared finalisation step trims, enforces sizes, merges
  tiny chunks and attaches metadata, so strategies are directly comparable.
- Default to `structure` (256 tokens, 32 overlap, minimum 32): it preserves headings for citation
  and keeps tables and lists whole. The other strategies are available per knowledge base, and
  M7 measures which one retrieves best.
- Move the ML dependencies (torch, sentence-transformers, tokenizers) from the `ml` extra into the
  core dependencies, because chunking and ingestion now need the tokenizer.

**Consequences.**
+ Chunk sizes match what the embedder sees, with no silent truncation.
+ One test suite enforces the same invariants (exact slices, full coverage, size bounds,
  determinism) on every strategy.
− The Docker image and CI install CPU-only PyTorch (several hundred MB).
− Changing the embedding model changes token counts, so documents must be re-chunked. Recording
  the config per document (and the model with it, in M3) makes this visible.

## ADR-010: Qdrant, embedded by default; database as source of truth

**Context.** The vector store must run on a 16 GB laptop with no extra services by default, scale
to a server deployment, support metadata filters (knowledge base, document), and stay consistent
with the relational database when a process crashes mid-write.

**Decision.**
- Use Qdrant through `qdrant-client`: embedded mode (local files) by default, server mode via
  `RAG_VECTOR_STORE__URL`. One API, tested against both in CI.
- One collection per embedding model, with knowledge bases as a payload filter.
- The database owns chunk text and metadata. Qdrant stores only vectors and ids. Publishing
  order: upsert new vectors, commit the database, delete old vectors. Search resolves hits
  against the database.
- Pin the client to the server's minor version (1.20).

**Alternatives.** FAISS needs custom persistence, filtering and deletion. Chroma is heavier and
offers less control over consistency. pgvector would tie the project to Postgres, whereas the
default here is SQLite.

**Consequences.**
+ No extra service by default. The same code scales to a Qdrant server.
+ Readers never see half-published documents, and crashes leave only harmless orphans.
− Two stores to keep in sync. Cleanup is best effort, and orphans are filtered at query time.
− Embedded mode is single-process (file lock) and uses exact search.

## ADR-011: Embedding cache and contextual embedding input

**Context.** Embedding is the slowest ingestion step on CPU, and reprocessing re-embeds mostly
unchanged text. Chunks out of context ("It rose 18%") embed poorly.

**Decision.** Cache passage vectors in the database by `sha256(model, kind, input)`, and embed
`title > section path` + chunk text, configurable through `RAG_EMBEDDING__CONTEXTUAL_HEADERS`.

**Consequences.**
+ Re-chunking or reprocessing costs milliseconds for unchanged text (measured: 16 s → 4 ms).
+ The vector carries the context the citation will show.
− The cache grows without eviction. Whether headers help retrieval is measured in M7, not
  assumed.

## ADR-012: BM25 with SQLite FTS5; RRF fusion; cross-encoder reranking

**Context.** Dense retrieval misses exact terms (codes, names, numbers), while keyword retrieval
misses paraphrases. Scores from the two are on incomparable scales. Answer quality needs a
relevance signal strong enough to decide whether to answer at all.

**Decision.**
- Keyword: SQLite FTS5 BM25 over chunks, with an external-content table and triggers. It is
  transactional with the chunks and adds no new service. The app owns and self-repairs it.
- Fusion: Reciprocal Rank Fusion (k = 60), which uses ranks only.
- Reranking: a local cross-encoder (ms-marco-MiniLM-L6-v2) over the top 20 fused candidates,
  with sigmoid scores (0–1) exposed for M5's evidence check.

**Alternatives.** Qdrant sparse vectors (BM25 needs client-side tokenisation, and fastembed needs
onnxruntime, which has no Intel-macOS build). An in-memory `rank_bm25` index has to be rebuilt
and isn't transactional. Elasticsearch or OpenSearch is too heavy for a 16 GB laptop. Weighted
score sums would need normalisation that is fragile across queries.

**Consequences.**
+ Exact-term and paraphrase queries both work. Every hit is explainable through its component
  scores.
+ The keyword index can never disagree with stored chunks.
− Reranking dominates query latency on CPU (~0.3–0.8 s).
− FTS5 ties keyword search to SQLite. The `KeywordIndex` boundary isolates it for a future
  PostgreSQL implementation.

## ADR-013: Grounded generation with an evidence gate, budgeted context and numbered citations

**Context.** On the reference CPU, prompt processing costs ~18 s per 1,000 tokens and dominates
answer latency. A 4B model will answer from its own knowledge if allowed to. Users need to be
able to verify every claim.

**Decision.**
- Refuse without calling the LLM when the best cross-encoder score is below a threshold (0.01,
  from M4 measurements).
- Give the model at most 1,000 tokens of evidence (counted with its own tokenizer), with
  near-duplicates removed, as numbered sources. Use a fixed system prompt (prompt-cache friendly)
  that requires `[n]` citations and an exact `NOT_FOUND` reply.
- Check every answer deterministically: invalid citations, uncited claims, numbers missing from
  the cited sources, lexical support. Report all of it in the response rather than silently
  rewriting answers.
- Stream over Server-Sent Events. Run retrieval and evidence selection before the stream
  starts, so failures still return proper HTTP errors.

**Alternatives.** An LLM-as-judge faithfulness check per answer (doubles latency; kept for
offline evaluation in M7). A larger context budget (linear latency cost). Free-text refusals
(unreliable to detect). Constrained JSON output with citation arrays (slower to stream, and
small models degrade under heavy format constraints).

**Consequences.**
+ Off-topic questions cost under 1 s. Every answer links each claim to a numbered source with
  page and section, plus machine-readable grounding signals.
+ The response exposes all the measurements M7 needs (scores, token counts, cache hits,
  timings).
− Evidence beyond 6 sources or 1,000 tokens is never seen by the model.
− The grounding checks are heuristics, not guarantees.

## ADR-014: Follow-up questions by standalone rewriting; answer snapshots in history

**Context.** Follow-up questions ("And contractors?") can't be searched on their own. On this
CPU every prompt token costs ~18 ms, and the server keeps one prompt cache slot.

**Decision.**
- Rewrite dependent follow-ups into standalone questions with a small, dedicated LLM prompt (last
  2 exchanges, answers shortened, citations removed). Run it only when a heuristic says the
  question depends on the history (configurable: auto, always, never).
- Answer the standalone question with the unchanged M5 pipeline, with no history in the answer
  prompt.
- Store each answer as a full snapshot (sources with text, scores, grounding) next to the
  messages.

**Alternatives.**
- *History in the answer prompt*: every follow-up grows the 18 s-per-1,000-token prompt, and
  retrieval would still search with the bare follow-up.
- *Concatenating the previous question for retrieval*: no LLM cost, but the model still can't
  resolve "it".
- *Sharing the answer system prompt with the rewriter, to keep the cache warm*: measured; rewrite
  quality dropped.
- *Storing only references to chunks*: history would break when documents are reprocessed.

**Consequences.**
+ The standalone question is visible and stored, so retrieval for a follow-up can be explained
  and evaluated.
+ Answer prompts stay small, and standalone questions cost nothing extra.
− Follow-ups cost 1–4 s more. (A cache eviction measured here was not reproduced in M8:
  llama-server's RAM prompt cache restores the shared prefix.)
− Snapshots duplicate chunk text per answer (a few KB each).

## ADR-015: Evaluation with quote-labelled evidence, deterministic metrics and isolated runs

**Context.** The spec asks for retrieval and answer metrics that compare chunking strategies,
embedding models, retrieval modes, top-K values and reranking. Earlier milestones left
parameters to measure: the evidence-gate threshold, the context budget, contextual headers. The
metrics must not need a paid judge model, and the only local LLM is the 4B model under test.

**Decision.**
- **Evidence is labelled as verbatim quotes, not chunk ids.** Chunk ids change with every
  chunking configuration; a quote can be located in any of them. A chunk *covers* a quote when
  it contains at least half of it. Before measuring anything, every quote is located in the
  extracted text (exactly once) and its page labels are checked. A mislabelled dataset fails the
  run instead of skewing the numbers.
- **Every metric is deterministic except one:** the LLM self-verification verdict, which is
  labelled as such and reported as agreement with the deterministic correctness labels.
  Correctness = key facts present (numbers matched as whole numbers). Answer relevance is an
  embedding cosine, reported as a proxy.
- **The production pipeline is evaluated, not a copy.** A runner builds the same service
  container as the API, in an isolated work directory (its own SQLite database, embedded Qdrant
  and uploads), and indexes the corpus through the normal upload path once per index setup.
- **Runs are queued and executed one at a time,** from the CLI or through the API (stored in an
  `evaluation_runs` table, with progress, the full JSON result and a Markdown report).
- **A small purpose-written dataset** (fictional company, five documents in all four formats,
  43 questions including unanswerable and multi-document ones) instead of a public benchmark.

**Alternatives.**
- *Chunk-id labels*: valid for one chunking configuration only.
- *LLM-as-judge for correctness (RAGAS-style)*: the only local judge is the model being judged
  (or a smaller one); with a 4B model the judge's error would be of the same size as the
  differences measured. Kept to the clearly labelled verification agreement.
- *A public dataset (e.g. a BEIR subset)*: no page-level PDF evidence, no unanswerable questions
  in the target domain, and English Wikipedia-style text the models were trained on.

**Consequences.**
+ Every number in a report can be traced to per-question rows (ranking, relevance flags, answer,
  citations) in the JSON result.
+ Comparing chunking configurations is fair: the same quotes are judged in every index.
− A 36-question answerable set: one question is 2.8 points. Small differences are noise.
− Questions written by the corpus author reuse its vocabulary, which favours keyword search.
− Key-fact matching misses correct paraphrases of numbers ("a quarter" for 25%).

## ADR-016: Traces stored in the application database, recorded by the services

**Context.** The spec asks to track processing, embedding, retrieval, reranking and LLM
latencies, total response time, retrieved chunks, prompt and generated tokens, and the model
configuration, and for a performance dashboard. The app is local, single-user and has no
infrastructure besides llama-server.

**Decision.**
- Services record one trace per operation (answer, conversation turn, search, document)
  through an injected `Tracer`. The trace holds stage durations, counts, tokens, models,
  settings, outcome and request id.
- Traces are stored in a `traces` table, capped and pruned, and read through
  `/observability/*`: lists, aggregates and the active configuration.
- llama-server's own prompt and decode timings are recorded next to wall-clock stages.

**Alternatives.**
- *OpenTelemetry with a collector and Jaeger/Tempo*: the standard for distributed systems,
  but it adds two services to a laptop deployment, for a single process with a sequential
  pipeline.
- *Prometheus metrics only*: good for aggregates, but loses the per-request detail (which
  question, which sources, which settings) needed to explain a slow or refused answer.
- *Logs only*: they already carry the request id and timings, but would need a log store to
  aggregate.

**Consequences.**
+ No new infrastructure. Every slow answer can be inspected with its question, stages and
  settings, and joined to its logs by request id.
+ The `Tracer` interface is where an OTLP or Prometheus exporter would plug in.
− Aggregates are computed on read, which suits thousands of traces, not millions.

## ADR-017: Web app with generated API types, query-cached server state and fetch-based SSE

**Context.** The spec asks for a React, TypeScript, Vite and Tailwind interface with knowledge
bases, documents, conversations, streaming answers, inline citations and a source panel. It
asks for a clean, responsive design without clutter. The backend already defines every
schema in OpenAPI, and streams answers as server-sent events from POST endpoints.

**Decision.**
- **API types** are generated from the backend's OpenAPI document (openapi-typescript), and
  CI checks the committed copy.
- **Server state** is held in TanStack Query: caching, invalidation after mutations, and
  polling only while documents process.
- **Streaming** reads the POST response body with `fetch` and a small SSE parser. The streaming
  turn sits above the routes, so it survives the move to a new conversation's URL.
- **Styling** is Tailwind with a small set of local primitives (button, badge, dialog), not a
  component library.
- **Answers** are rendered as plain text with citation buttons.

**Alternatives.**
- *Hand-written types*: they drift silently from the API.
- *A typed client generator (e.g. orval)*: more generated code than this API's handful of endpoint groups needs.
- *`EventSource`*: GET only, and the questions are POST bodies.
- *A component library (MUI, shadcn/ui)*: heavier, and harder to keep to the minimal look the
  spec asks for.
- *Redux or Zustand for server data*: they reimplement caching that TanStack Query provides.

**Consequences.**
+ A backend schema change breaks the frontend's type check or CI, not the user.
+ Streaming, stop and errors have unit and page tests with a mocked `fetch`, and the
  disconnect path is tested against a real server on the backend side.
− TypeScript is pinned to 5.9 until the lint and type-generation tools support 6 or 7.
− No Markdown in answers: structured model output displays as plain text.

## ADR-018: Charts as small SVG components, held to explicit chart rules

**Context.** M10 needs a few charts on the dashboard and the evaluation pages:
- latency over time (two series);
- requests per time bucket;
- relative stage and variant costs.

Most comparisons are better as tables. The spec asks for a clean interface without clutter.

**Decision.**
- **Three components, hand-written in SVG:** a line chart, a column chart and a bar list.
- **Rules every chart follows:**
  - one y-axis;
  - two colours, from a validated palette;
  - legend and end labels for more than one series;
  - a crosshair or per-mark tooltip, with keyboard access;
  - a "Show table" view with every value.
- **Tables for comparisons.** Comparing variants is done in tables, not charts.

**Alternatives.**
- *Recharts or Chart.js*: tens of KB more JavaScript, and their defaults (dual axes,
  animation, colour cycling) would be overridden almost entirely to meet the rules above.
- *A heatmap for the metric pivot*: colour would stand in for numbers that readers need
  to compare exactly. Bold for the best value does the job.

**Consequences.**
+ About 700 lines of chart code (Prettier-formatted) that the tests exercise (keyboard stepping, tooltips,
  whole-number axes, table views).
+ Charts look and behave like the rest of the interface.
− Adding a new chart type means writing it. Scatter plots or histograms would make a library
  worth reconsidering.
