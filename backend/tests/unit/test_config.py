from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def make(**kwargs: object) -> Settings:
    return Settings(_env_file=None, **kwargs)  # type: ignore[arg-type]


def test_defaults_derive_sqlite_url_from_data_dir(tmp_path: Path) -> None:
    settings = make(data_dir=tmp_path)
    assert settings.database_url == f"sqlite:///{tmp_path.resolve() / 'rag.db'}"
    assert settings.is_sqlite


def test_explicit_database_url_is_kept(tmp_path: Path) -> None:
    url = "postgresql+psycopg://user:pw@localhost:5432/rag"
    settings = make(data_dir=tmp_path, database_url=url)
    assert settings.database_url == url
    assert not settings.is_sqlite


def test_env_vars_with_prefix_and_nested_delimiter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("RAG_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_LOG_LEVEL", "debug")
    monkeypatch.setenv("RAG_LLM__BASE_URL", "http://llm.internal:9000")
    monkeypatch.setenv("RAG_LLM__REQUEST_TIMEOUT_S", "30")
    monkeypatch.setenv("RAG_CORS_ORIGINS", '["http://a.test", "http://b.test"]')

    settings = make()

    assert settings.data_dir == tmp_path.resolve()
    assert settings.log_level == "DEBUG"
    assert str(settings.llm.base_url) == "http://llm.internal:9000/"
    assert settings.llm.request_timeout_s == 30
    assert settings.cors_origins == ["http://a.test", "http://b.test"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("environment", "staging"),
        ("log_level", "LOUD"),
    ],
)
def test_invalid_values_are_rejected(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        make(**{field: value})


def test_llm_timeouts_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        make(llm={"request_timeout_s": 0})
