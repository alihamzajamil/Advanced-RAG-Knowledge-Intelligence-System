"""Keyword index (FTS5 BM25), Reciprocal Rank Fusion and reranker scoring."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from sqlalchemy import Engine, text

from app.core.config import Settings
from app.database.session import create_db_engine
from app.services.reranking.cross_encoder import sigmoid
from app.services.retrieval.fusion import reciprocal_rank_fusion
from app.services.retrieval.keyword import (
    KeywordIndex,
    KeywordIndexUnsupportedError,
    is_fts_object,
    match_expression,
    query_terms,
)

# --- query analysis -----------------------------------------------------------------------------


def test_query_terms_drop_stopwords_and_duplicates() -> None:
    assert query_terms("How often do the Passwords rotate? Passwords!") == [
        "often",
        "passwords",
        "rotate",
    ]
    assert query_terms("what is it?") == []
    assert len(query_terms(" ".join(f"w{i}" for i in range(100)))) == 32


def test_match_expression_quotes_every_term() -> None:
    assert match_expression(["password", "rotate"]) == '"password" OR "rotate"'
    # FTS syntax in user input stays literal text.
    assert match_expression(['text:x" OR "y*']) == '"text:x"" OR ""y*"'


def test_fts_objects_are_recognised_for_alembic() -> None:
    assert is_fts_object("chunks_fts") and is_fts_object("chunks_fts_docsize")
    assert not is_fts_object("chunks")


# --- keyword index ------------------------------------------------------------------------------


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    engine = create_db_engine(settings.database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO knowledge_bases (id, name, description, created_at, updated_at) "
                "VALUES ('kb1', 'One', '', '2026-01-01', '2026-01-01'), "
                "('kb2', 'Two', '', '2026-01-01', '2026-01-01')"
            )
        )
        for kb, doc in (("kb1", "d1"), ("kb1", "d2"), ("kb2", "d3")):
            connection.execute(
                text(
                    "INSERT INTO documents (id, knowledge_base_id, filename, format, size_bytes, "
                    "sha256, storage_key, status, warnings, created_at, updated_at) VALUES "
                    "(:id, :kb, 'f', 'txt', 1, :id, 'k', 'ready', '[]', '2026-01-01', "
                    "'2026-01-01')"
                ),
                {"id": doc, "kb": kb},
            )
    yield engine
    engine.dispose()


def add_chunk(
    engine: Engine, chunk_id: str, doc: str, kb: str, body: str, path: str = "[]"
) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO chunks (id, document_id, knowledge_base_id, ordinal, char_start, "
                "char_end, text, token_count, section_path, section_paths) VALUES "
                "(:id, :doc, :kb, :ord, 0, 1, :text, 1, :path, '[]')"
            ),
            {
                "id": chunk_id,
                "doc": doc,
                "kb": kb,
                "ord": hash(chunk_id) % 10_000,
                "text": body,
                "path": path,
            },
        )


def ids(index: KeywordIndex, query: str, kbs: list[str], **kwargs: object) -> list[str]:
    return [h.chunk_id for h in index.search(query, knowledge_base_ids=kbs, limit=10, **kwargs)]  # type: ignore[arg-type]


def test_bm25_ranks_stems_folds_accents_and_scopes(engine: Engine) -> None:
    index = KeywordIndex(engine)
    index.ensure()
    add_chunk(engine, "c1", "d1", "kb1", "Passwords rotate every ninety days. Passwords matter.")
    add_chunk(engine, "c2", "d1", "kb1", "The café serves naïve customers a password reset.")
    add_chunk(engine, "c3", "d2", "kb1", "Vacation days carry over for one year.")
    add_chunk(engine, "c4", "d3", "kb2", "Passwords rotate in the other knowledge base.")
    add_chunk(engine, "c5", "d2", "kb1", "Unrelated text.", path='["Password Policy"]')

    # "rotating" stems to "rotate"; c1 matches two terms (and "passwords" twice) so ranks first.
    assert ids(index, "rotating passwords", ["kb1"])[0] == "c1"
    assert set(ids(index, "rotating passwords", ["kb1"])) == {"c1", "c2", "c5"}  # c5: headings
    assert ids(index, "cafe naive", ["kb1"]) == ["c2"]
    assert ids(index, "passwords", ["kb2"]) == ["c4"]
    assert set(ids(index, "passwords", ["kb1", "kb2"])) == {"c1", "c2", "c4", "c5"}
    assert ids(index, "passwords", ["kb1"], document_ids=["d2"]) == ["c5"]
    assert ids(index, "passwords", ["kb1"], document_ids=[]) == []
    assert ids(index, "what is the", ["kb1"]) == []  # only stopwords
    assert ids(index, 'passwords" OR text:*', ["kb1"])  # injection attempt is just words
    scores = [h.score for h in index.search("passwords", knowledge_base_ids=["kb1"], limit=10)]
    assert scores == sorted(scores, reverse=True) and all(s > 0 for s in scores)


def test_index_follows_deletes_including_cascades(engine: Engine) -> None:
    index = KeywordIndex(engine)
    index.ensure()
    add_chunk(engine, "c1", "d1", "kb1", "encryption keys")
    add_chunk(engine, "c2", "d3", "kb2", "encryption keys")
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM chunks WHERE id = 'c1'"))
        connection.execute(text("DELETE FROM knowledge_bases WHERE id = 'kb2'"))  # cascades
    assert ids(index, "encryption", ["kb1", "kb2"]) == []


def test_ensure_rebuilds_an_out_of_sync_index(engine: Engine) -> None:
    index = KeywordIndex(engine)
    assert index.ensure() is True  # created
    add_chunk(engine, "c1", "d1", "kb1", "quarterly revenue")
    assert index.ensure() is False  # in sync: nothing to do
    # Simulate a batch migration: triggers dropped, rows written without them.
    with engine.begin() as connection:
        connection.execute(text("DROP TRIGGER chunks_fts_after_insert"))
    add_chunk(engine, "c2", "d1", "kb1", "annual revenue")
    assert ids(index, "annual", ["kb1"]) == []
    assert index.ensure() is True
    assert ids(index, "annual", ["kb1"]) == ["c2"]
    add_chunk(engine, "c3", "d1", "kb1", "annual budget")  # trigger recreated
    assert set(ids(index, "annual", ["kb1"])) == {"c2", "c3"}


def test_keyword_index_requires_sqlite() -> None:
    postgres = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    with pytest.raises(KeywordIndexUnsupportedError, match="FTS5"):
        KeywordIndex(postgres)  # type: ignore[arg-type]


# --- fusion -------------------------------------------------------------------------------------


def test_rrf_scores_follow_the_formula() -> None:
    fused = reciprocal_rank_fusion({"dense": ["a", "b", "c"], "keyword": ["c", "a"]}, k=60)
    by_id = {item.item_id: item for item in fused}
    assert by_id["a"].score == pytest.approx(1 / 61 + 1 / 62)
    assert by_id["c"].score == pytest.approx(1 / 63 + 1 / 61)
    assert by_id["b"].score == pytest.approx(1 / 62)
    assert [item.item_id for item in fused] == ["a", "c", "b"]
    assert by_id["a"].ranks == {"dense": 1, "keyword": 2}
    assert by_id["b"].ranks == {"dense": 2}


def test_rrf_rewards_agreement_over_a_single_top_rank() -> None:
    fused = reciprocal_rank_fusion({"dense": ["solo", "both"], "keyword": ["x", "both"]})
    assert fused[0].item_id == "both"


def test_rrf_weights_ties_and_duplicates() -> None:
    weighted = reciprocal_rank_fusion(
        {"dense": ["a"], "keyword": ["b"]}, weights={"dense": 1.0, "keyword": 2.0}
    )
    assert [item.item_id for item in weighted] == ["b", "a"]
    tie = reciprocal_rank_fusion({"dense": ["a"], "keyword": ["b"]})
    assert [item.item_id for item in tie] == ["a", "b"]  # equal scores: first appearance
    duplicate = reciprocal_rank_fusion({"dense": ["a", "a", "b"]})
    assert duplicate[0].score == pytest.approx(1 / 61) and duplicate[1].ranks == {"dense": 3}
    assert reciprocal_rank_fusion({}) == []
    with pytest.raises(ValueError):
        reciprocal_rank_fusion({"dense": ["a"]}, k=-1)


# --- reranker scores ----------------------------------------------------------------------------


def test_sigmoid_maps_logits_to_probabilities_without_overflow() -> None:
    assert sigmoid(0) == 0.5
    assert sigmoid(9.7) > 0.999 and sigmoid(-11.0) < 0.0001
    assert sigmoid(-1000) == 0.0 and sigmoid(1000) == 1.0
