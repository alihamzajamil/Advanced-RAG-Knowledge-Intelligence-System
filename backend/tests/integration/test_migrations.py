"""Alembic environment runs against an isolated database and matches the ORM metadata."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

import app.models  # noqa: F401 - registers models
from app.database.base import Base
from app.database.migrations import SchemaOutOfDateError, alembic_config, ensure_schema_current

pytestmark = pytest.mark.integration


def test_upgrade_head_creates_database_at_head(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "rag.db"
    url = f"sqlite:///{db_path}"
    config = alembic_config(url)

    command.upgrade(config, "head")

    assert db_path.exists()
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()
    assert current == ScriptDirectory.from_config(config).get_current_head()


def test_downgrade_base_round_trips(tmp_path: Path) -> None:
    config = alembic_config(f"sqlite:///{tmp_path / 'rag.db'}")
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_migrations_match_models(tmp_path: Path) -> None:
    """Every model change must come with a migration (same check as `alembic check` in CI)."""
    url = f"sqlite:///{tmp_path / 'rag.db'}"
    command.upgrade(alembic_config(url), "head")
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    finally:
        engine.dispose()
    assert diff == []


def test_schema_check_rejects_unmigrated_database(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    try:
        with pytest.raises(SchemaOutOfDateError, match="alembic upgrade head"):
            ensure_schema_current(engine)
    finally:
        engine.dispose()
