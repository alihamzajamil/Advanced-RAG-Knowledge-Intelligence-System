"""Alembic migration environment.

Uses the application's settings and metadata so migrations always target the same database as
the app. ``render_as_batch`` makes ALTER operations work on SQLite (which cannot alter most
constraints in place) while remaining a no-op wrapper on PostgreSQL.
"""

from __future__ import annotations

from logging.config import fileConfig
from pathlib import Path
from typing import Any

from alembic import context
from sqlalchemy.engine import make_url

import app.models  # noqa: F401  - registers every model on Base.metadata
from app.core.config import get_settings
from app.database.base import Base
from app.database.session import create_db_engine
from app.database.types import UTCDateTime
from app.services.retrieval.keyword import is_fts_object

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def render_item(type_: str, obj: Any, autogen_context: Any) -> str | bool:
    """Render app-specific column types as plain SQLAlchemy types.

    Migrations must not import application code (it changes over time), so ``UTCDateTime`` is
    written as the ``DateTime(timezone=True)`` it wraps; timezone handling stays in the app.
    """
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    return False


def include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    """Skip the FTS5 keyword index: derived data the application creates and rebuilds itself
    (app/services/retrieval/keyword.py), not part of the migrated schema."""
    return not (type_ == "table" and name is not None and is_fts_object(name))


def _database_url() -> str:
    # Tests pass an explicit URL through config attributes; otherwise use app settings.
    url = config.attributes.get("database_url")
    return str(url) if url else get_settings().database_url


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a database connection (``alembic upgrade --sql``)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        render_item=render_item,
        include_object=include_object,
        literal_binds=True,
        render_as_batch=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live database."""
    url = _database_url()
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database not in (None, "", ":memory:"):
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(url)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            render_item=render_item,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
