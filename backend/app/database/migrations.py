"""Programmatic access to Alembic migrations."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


class SchemaOutOfDateError(RuntimeError):
    """The database is not at the latest migration."""


def alembic_config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = database_url
    config.attributes["configure_logger"] = False
    return config


def upgrade_to_head(database_url: str) -> None:
    """Apply all pending migrations (used by tests and tooling)."""
    command.upgrade(alembic_config(database_url), "head")


def ensure_schema_current(engine: Engine) -> None:
    """Fail fast with an actionable message instead of 'no such table' errors later."""
    head = ScriptDirectory.from_config(
        alembic_config(engine.url.render_as_string(hide_password=False))
    ).get_current_head()
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
    if current != head:
        raise SchemaOutOfDateError(
            f"Database schema is at revision {current or 'none'} but the code expects {head}. "
            "Run `uv run alembic upgrade head` in backend/ (Docker does this automatically)."
        )
