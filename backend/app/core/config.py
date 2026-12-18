"""Application configuration.

All runtime configuration comes from environment variables (prefix ``RAG_``) or a ``.env`` file,
validated by Pydantic. Nested groups use a double underscore, e.g. ``RAG_LLM__BASE_URL``.
Nothing in the codebase should read ``os.environ`` directly: inject :class:`Settings` instead.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repository root is three levels above ``app``.
REPO_ROOT = Path(__file__).resolve().parents[3]

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
Environment = Literal["development", "test", "production"]


class LLMSettings(BaseModel):
    """Connection settings for the llama.cpp server (``llama-server``)."""

    base_url: HttpUrl = HttpUrl("http://127.0.0.1:8080")
    request_timeout_s: float = Field(default=120.0, gt=0)
    health_timeout_s: float = Field(default=2.0, gt=0)


class GenerationSettings(BaseModel):
    """Grounded answer generation (M5). Budgets follow the measured CPU prefill speed: every
    1,000 prompt tokens cost ~18 s on the reference laptop (docs/performance.md)."""

    context_tokens: int = Field(
        default=1000, ge=100, le=16000, description="Evidence budget, in LLM tokens."
    )
    max_sources: int = Field(default=6, ge=1, le=20)
    retrieval_top_k: int = Field(default=10, ge=1, le=50)
    max_answer_tokens: int = Field(default=400, ge=16, le=4096)
    temperature: float = Field(default=0.1, ge=0, le=2)
    # Below this cross-encoder score the best hit is not evidence: answer "not found" without
    # calling the LLM. Calibrated in M7 on the halvard dataset: off-topic questions scored at most
    # 0.0003, answerable ones at least 0.0065 (0.01 refused one answerable question).
    min_rerank_score: float = Field(default=0.003, ge=0, le=1)
    # Second LLM pass that checks the answer against its sources (reuses the cached prompt).
    verify: bool = False
    verify_max_tokens: int = Field(default=150, ge=16, le=1024)


RewriteMode = Literal["auto", "always", "never"]


class ConversationSettings(BaseModel):
    """Follow-up questions (M6). A rewrite is a full LLM call (measured cost in the docs), so
    ``auto`` runs it only when a question looks like it depends on the conversation."""

    rewrite: RewriteMode = "auto"
    history_turns: int = Field(
        default=2, ge=1, le=10, description="Exchanges shown to the rewriter."
    )
    history_answer_chars: int = Field(default=400, ge=50, le=4000)
    rewrite_max_tokens: int = Field(default=96, ge=16, le=512)


class IngestionSettings(BaseModel):
    """Upload limits and document-processing behaviour."""

    max_upload_mb: float = Field(default=50, gt=0)
    max_files_per_upload: int = Field(default=20, ge=1, le=200)
    max_pdf_pages: int = Field(default=2000, ge=1)
    # DOCX files are ZIP archives: bound what they may expand to (zip-bomb protection).
    docx_max_uncompressed_mb: float = Field(default=200, gt=0)
    docx_max_compression_ratio: float = Field(default=100, gt=1)
    docx_max_zip_entries: int = Field(default=10_000, ge=1)
    # A PDF averaging fewer extracted characters per page than this is treated as scanned.
    min_chars_per_page: int = Field(default=20, ge=0)
    worker_threads: int = Field(default=1, ge=1, le=8)

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)

    @property
    def docx_max_uncompressed_bytes(self) -> int:
        return int(self.docx_max_uncompressed_mb * 1024 * 1024)


ChunkingStrategy = Literal["fixed", "recursive", "semantic", "structure"]
SizeUnit = Literal["tokens", "words"]


class ChunkingConfig(BaseModel):
    """How documents are split into chunks. Used as the global default and per knowledge base.

    Sizes are measured in ``size_unit``: ``tokens`` of the embedding model's tokenizer (what the
    embedder actually sees; the default) or whitespace-separated ``words``.
    """

    model_config = ConfigDict(extra="forbid")

    strategy: ChunkingStrategy = "structure"
    size_unit: SizeUnit = "tokens"
    chunk_size: int = Field(default=256, ge=16, le=4096, description="Target chunk size.")
    chunk_overlap: int = Field(
        default=32, ge=0, description="Overlap between consecutive chunks (fixed, recursive)."
    )
    min_chunk_size: int = Field(
        default=32, ge=1, description="Smaller chunks are merged into a neighbour when possible."
    )
    max_chunk_size: int = Field(
        default=480,
        ge=16,
        le=8192,
        description="Hard upper bound; below the embedding model's 512-token limit by default.",
    )
    semantic_breakpoint_percentile: float = Field(
        default=90, gt=0, lt=100, description="Semantic: split where sentence distance exceeds it."
    )
    semantic_buffer_size: int = Field(
        default=1, ge=0, le=5, description="Semantic: neighbouring sentences embedded together."
    )

    @model_validator(mode="after")
    def _check_sizes(self) -> ChunkingConfig:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        if not self.min_chunk_size <= self.chunk_size <= self.max_chunk_size:
            raise ValueError("sizes must satisfy min_chunk_size <= chunk_size <= max_chunk_size")
        return self


class ModelSettings(BaseModel):
    """Where local model weights live (see scripts/download_models.py)."""

    models_dir: Path = REPO_ROOT / "models"

    @property
    def hf_dir(self) -> Path:
        return self.models_dir / "hf"


class EmbeddingSettings(BaseModel):
    model_name: str = "BAAI/bge-small-en-v1.5"
    batch_size: int = Field(default=32, ge=1, le=512)
    # Instruction prefixes some models expect. ``None`` = the model's documented default
    # (see app/services/embeddings/presets.py); "" = no prefix.
    query_prefix: str | None = None
    passage_prefix: str | None = None
    cache_enabled: bool = Field(
        default=True, description="Reuse stored vectors for chunk texts already embedded."
    )
    contextual_headers: bool = Field(
        default=True,
        description=(
            "Embed each chunk as 'title > section path' + text. Stored text and citations are "
            "unchanged; only the vector gets the context."
        ),
    )


RetrievalMode = Literal["dense", "keyword", "hybrid"]


class RetrievalSettings(BaseModel):
    """Defaults for search requests; each request can override mode, rerank and top_k."""

    mode: RetrievalMode = "hybrid"
    candidates: int = Field(
        default=50, ge=1, le=500, description="Candidates taken from each retriever."
    )
    rrf_k: int = Field(default=60, ge=0, le=1000, description="RRF rank damping constant.")
    dense_weight: float = Field(default=1.0, ge=0, le=10)
    keyword_weight: float = Field(default=1.0, ge=0, le=10)
    rerank: bool = True
    rerank_candidates: int = Field(
        default=20, ge=1, le=200, description="Top fused candidates scored by the reranker."
    )
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L6-v2"
    rerank_batch_size: int = Field(default=16, ge=1, le=256)


class VectorStoreSettings(BaseModel):
    """Qdrant. Embedded (files under ``data_dir/qdrant``) unless ``url`` names a server."""

    url: str | None = Field(default=None, description="e.g. http://localhost:6333")
    api_key: SecretStr | None = None
    collection_prefix: str = Field(default="rag_chunks", pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    upsert_batch_size: int = Field(default=256, ge=1, le=4096)
    timeout_s: float = Field(default=10.0, gt=0, le=300)


class ObservabilitySettings(BaseModel):
    # Store a trace (stage timings, tokens, counts, model configuration) per answer, search,
    # conversation turn and processed document.
    enabled: bool = True
    # Oldest traces beyond this are deleted (checked every 100 traces).
    max_traces: int = Field(default=20000, ge=100, le=1_000_000)
    # Keep the question text (first 300 characters) in answer and search traces.
    store_questions: bool = True


class EvaluationSettings(BaseModel):
    # Datasets, corpora and experiment presets (evaluation/datasets, corpus, configs).
    dir: Path = REPO_ROOT / "evaluation"
    # Runs queued through the API execute one at a time; a run that exceeds this is stopped.
    max_run_s: float = Field(default=6 * 3600, gt=0)


class RateLimitSettings(BaseModel):
    """Per-client request limits (token buckets: the limit is also the burst size).

    Enforced in process memory, so the limits apply per backend process. Health checks are
    never limited.
    """

    enabled: bool = True
    # Answer generation: /ask and conversation turns (each holds the single llama-server slot).
    llm_per_minute: int = Field(default=20, ge=1)
    # CPU-heavy requests: search, uploads, reprocessing, chunking previews, starting evaluations.
    compute_per_minute: int = Field(default=60, ge=1)
    # Everything else (reads, polling, small writes).
    default_per_minute: int = Field(default=600, ge=1)
    # Identify clients by the first X-Forwarded-For address. Enable only behind a reverse proxy
    # that sets it (the Compose frontend does); otherwise clients could pick their own identity.
    trust_forwarded_for: bool = False


class Settings(BaseSettings):
    """Top-level application settings."""

    model_config = SettingsConfigDict(
        env_prefix="RAG_",
        env_nested_delimiter="__",
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "RAG Knowledge Intelligence"
    environment: Environment = "development"
    log_level: LogLevel = "INFO"
    log_json: bool = False

    data_dir: Path = REPO_ROOT / "data"
    database_url: str = ""
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    rate_limit: RateLimitSettings = Field(default_factory=RateLimitSettings)

    llm: LLMSettings = Field(default_factory=LLMSettings)
    ingestion: IngestionSettings = Field(default_factory=IngestionSettings)
    models: ModelSettings = Field(default_factory=ModelSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    vector_store: VectorStoreSettings = Field(default_factory=VectorStoreSettings)
    retrieval: RetrievalSettings = Field(default_factory=RetrievalSettings)
    generation: GenerationSettings = Field(default_factory=GenerationSettings)
    conversations: ConversationSettings = Field(default_factory=ConversationSettings)
    evaluation: EvaluationSettings = Field(default_factory=EvaluationSettings)
    observability: ObservabilitySettings = Field(default_factory=ObservabilitySettings)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _derive_paths(self) -> Settings:
        self.data_dir = self.data_dir.expanduser().resolve()
        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir / 'rag.db'}"
        return self

    @property
    def uploads_dir(self) -> Path:
        """Where uploaded originals are stored (names are server-generated, never user input)."""
        return self.data_dir / "uploads"

    @property
    def qdrant_path(self) -> Path:
        """Storage for embedded Qdrant (used when ``vector_store.url`` is unset)."""
        return self.data_dir / "qdrant"

    @property
    def evaluation_work_dir(self) -> Path:
        """Scratch space for evaluation runs (isolated databases and indexes, deleted after)."""
        return self.data_dir / "evaluation-work"

    @property
    def is_sqlite(self) -> bool:
        """Whether the configured database is SQLite (enables SQLite-specific pragmas)."""
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance (cached; tests construct their own)."""
    return Settings()
