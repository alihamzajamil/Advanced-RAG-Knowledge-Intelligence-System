"""Shared test fixtures.

Every test gets an isolated data directory and SQLite database under ``tmp_path``; nothing
touches the developer's real ``data/`` directory, a running llama-server or model weights
(chunking uses whitespace words and a hashing embedder; see tests/fakes.py). Vectors go to a
real embedded Qdrant under ``tmp_path``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import LLMSettings, Settings
from app.database.migrations import upgrade_to_head
from tests.fakes import create_test_app

# Port 9 (discard) on loopback: nothing listens there, so connections fail fast.
UNREACHABLE_LLM_URL = "http://127.0.0.1:9"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Isolated settings with a migrated database (the real migrations, not create_all)."""
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        data_dir=tmp_path / "data",
        llm=LLMSettings(base_url=UNREACHABLE_LLM_URL, health_timeout_s=0.5),  # type: ignore[arg-type]
    )
    upgrade_to_head(settings.database_url)
    return settings


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_test_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    # Context manager runs the lifespan (engine + HTTP client setup/teardown).
    with TestClient(app) as test_client:
        yield test_client
