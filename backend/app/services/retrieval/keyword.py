"""Keyword retrieval: BM25 over chunks with SQLite FTS5.

The index is an *external-content* FTS5 table over ``chunks`` (no duplicated text), kept in sync
by triggers. Writes to chunks and to the index are therefore in the same transaction: keyword
search can never disagree with the stored chunks, unlike a separate search engine.

The index is derived data managed by the application, not by migrations (Alembic ignores it):

* :meth:`KeywordIndex.ensure` creates the table and triggers when missing, and
* rebuilds the index when it no longer matches the chunks (e.g. after a batch migration
  recreated ``chunks``, which drops its triggers and may renumber rowids).

Text analysis (FTS5 ``porter unicode61 remove_diacritics 2``): Unicode word tokens, lower-cased,
accents folded, Porter-stemmed ("rotating" matches "rotate"). Scores are Okapi BM25
(k1 = 1.2, b = 0.75) over two columns: chunk text and its section headings (weight 0.5).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Engine, text

from app.core.errors import AppError
from app.core.logging import get_logger

logger = get_logger(__name__)

FTS_TABLE = "chunks_fts"  # also spelled out in the SQL below
TEXT_WEIGHT = 1.0
HEADINGS_WEIGHT = 0.5
MAX_QUERY_TERMS = 32

# Very common English words: they carry little meaning and would match almost every chunk.
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "do",
        "does",
        "did",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "you",
        "your",
    ]
)

_WORD = re.compile(r"\w+", re.UNICODE)

_DDL = [
    """CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
        text, section_path,
        content='chunks', content_rowid='rowid',
        tokenize='porter unicode61 remove_diacritics 2'
    )""",
    """CREATE TRIGGER IF NOT EXISTS chunks_fts_after_insert AFTER INSERT ON chunks BEGIN
        INSERT INTO chunks_fts(rowid, text, section_path)
        VALUES (new.rowid, new.text, new.section_path);
    END""",
    """CREATE TRIGGER IF NOT EXISTS chunks_fts_after_delete AFTER DELETE ON chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text, section_path)
        VALUES ('delete', old.rowid, old.text, old.section_path);
    END""",
    """CREATE TRIGGER IF NOT EXISTS chunks_fts_after_update AFTER UPDATE ON chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text, section_path)
        VALUES ('delete', old.rowid, old.text, old.section_path);
        INSERT INTO chunks_fts(rowid, text, section_path)
        VALUES (new.rowid, new.text, new.section_path);
    END""",
]
_TRIGGERS = ("chunks_fts_after_insert", "chunks_fts_after_delete", "chunks_fts_after_update")


class KeywordIndexUnsupportedError(AppError):
    status_code = 500
    code = "keyword_index_unsupported"


@dataclass(frozen=True)
class KeywordHit:
    chunk_id: str
    score: float  # BM25: higher is more relevant; comparable only within one query


def is_fts_object(name: str) -> bool:
    """FTS5 tables (and their shadow tables), for Alembic to ignore."""
    return name == FTS_TABLE or name.startswith(f"{FTS_TABLE}_")


def query_terms(query: str) -> list[str]:
    """Distinct meaningful words of ``query``, in order (stopwords removed)."""
    terms: list[str] = []
    for word in _WORD.findall(query.lower()):
        if word not in STOPWORDS and word not in terms:
            terms.append(word)
    return terms[:MAX_QUERY_TERMS]


def match_expression(terms: Sequence[str]) -> str:
    """An FTS5 query matching any term. Every term is quoted, so user input is never parsed as
    FTS syntax (no column filters, NEAR, prefix or boolean operators can be injected)."""
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


class KeywordIndex:
    def __init__(self, engine: Engine) -> None:
        if engine.dialect.name != "sqlite":
            raise KeywordIndexUnsupportedError(
                "Keyword search uses SQLite FTS5; other databases need a different keyword "
                f"index (e.g. PostgreSQL full-text search). Configured: {engine.dialect.name}."
            )
        self._engine = engine

    def ensure(self) -> bool:
        """Create the index if missing and rebuild it if out of sync. Returns True if rebuilt."""
        with self._engine.begin() as connection:
            existing = set(
                connection.scalars(
                    text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
                ).all()
            )
            created = not all(trigger in existing for trigger in _TRIGGERS)
            for statement in _DDL:
                connection.execute(text(statement))
            # Every chunk must be indexed under its current rowid, and nothing else.
            unindexed = connection.scalar(
                text(
                    "SELECT count(*) FROM chunks c LEFT JOIN chunks_fts_docsize d "
                    "ON d.id = c.rowid WHERE d.id IS NULL"
                )
            )
            indexed = connection.scalar(text("SELECT count(*) FROM chunks_fts_docsize"))
            chunks = connection.scalar(text("SELECT count(*) FROM chunks"))
            if created or unindexed or indexed != chunks:
                connection.execute(text("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')"))
                logger.info(
                    "keyword_index.rebuilt",
                    chunks=chunks,
                    previously_indexed=indexed,
                    reason="created" if created else "out_of_sync",
                )
                return True
        return False

    def search(
        self,
        query: str,
        *,
        knowledge_base_ids: Sequence[str],
        limit: int,
        document_ids: Sequence[str] | None = None,
    ) -> list[KeywordHit]:
        terms = query_terms(query)
        if not terms or not knowledge_base_ids:
            return []
        kb_params = {f"kb{i}": kb for i, kb in enumerate(knowledge_base_ids)}
        where = [
            f"{FTS_TABLE} MATCH :match",
            f"c.knowledge_base_id IN ({', '.join(':' + key for key in kb_params)})",
        ]
        doc_params: dict[str, str] = {}
        if document_ids is not None:
            if not document_ids:
                return []
            doc_params = {f"doc{i}": doc for i, doc in enumerate(document_ids)}
            where.append(f"c.document_id IN ({', '.join(':' + key for key in doc_params)})")
        rank = f"bm25({FTS_TABLE}, {TEXT_WEIGHT}, {HEADINGS_WEIGHT})"
        statement = text(
            f"SELECT c.id, {rank} AS rank FROM {FTS_TABLE} "  # noqa: S608 - constants only
            f"JOIN chunks c ON c.rowid = {FTS_TABLE}.rowid "
            f"WHERE {' AND '.join(where)} ORDER BY rank LIMIT :limit"
        )
        with self._engine.connect() as connection:
            rows = connection.execute(
                statement,
                {"match": match_expression(terms), "limit": limit, **kb_params, **doc_params},
            ).all()
        # FTS5's bm25() is negated so that ascending order is best-first.
        return [KeywordHit(chunk_id=row[0], score=-float(row[1])) for row in rows]
