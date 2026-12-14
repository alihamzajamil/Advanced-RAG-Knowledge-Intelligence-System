"""Application configuration.

All runtime configuration comes from environment variables (prefix ``RAG_``) or a ``.env`` file,
validated by Pydantic. Nested groups use a double underscore, e.g. ``RAG_LLM__BASE_URL``.
Nothing in the codebase should read ``os.environ`` directly: inject :class:`Settings` instead.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator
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

    llm: LLMSettings = Field(default_factory=LLMSettings)
    ingestion: IngestionSettings = Field(default_factory=IngestionSettings)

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
    def is_sqlite(self) -> bool:
        """Whether the configured database is SQLite (enables SQLite-specific pragmas)."""
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance (cached; tests construct their own)."""
    return Settings()
