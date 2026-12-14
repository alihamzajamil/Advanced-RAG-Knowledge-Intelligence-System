from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from app.database.session import check_database, create_db_engine


def test_sqlite_engine_applies_pragmas(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'test.db'}")
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"
            assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert connection.execute(text("PRAGMA busy_timeout")).scalar() == 5000
    finally:
        engine.dispose()


def test_check_database_succeeds_on_reachable_db(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'test.db'}")
    try:
        check_database(engine)
    finally:
        engine.dispose()
