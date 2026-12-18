"""Chunking with the real embedding model's tokenizer and weights (run locally: -m models)."""

from __future__ import annotations

import itertools

import pytest

from app.core.config import ChunkingConfig, Settings
from app.services.chunking.chunker import DocumentChunker
from app.services.embeddings.sentence_transformer import SentenceTransformerEmbedder
from app.services.models import ModelNotAvailableError, local_model_dir
from app.services.text.tokenization import HuggingFaceTokenizer, TokenIndex
from tests.chunking import h, p, view

pytestmark = pytest.mark.models


@pytest.fixture(scope="module")
def model_dir():  # type: ignore[no-untyped-def]
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    try:
        return local_model_dir(settings.embedding.model_name, settings.models.hf_dir)
    except ModelNotAvailableError:
        pytest.skip("embedding model not downloaded")


def test_hf_tokenizer_offsets_are_exact_and_untruncated(model_dir) -> None:  # type: ignore[no-untyped-def]
    tokenizer = HuggingFaceTokenizer(model_dir)
    text = "Naïve café revenue rose 18.5% — see Table 2. " * 200
    spans = tokenizer.spans(text)
    assert len(spans) > 512  # the model's 512 limit must not truncate chunking
    # Offsets point into the original text even though the tokenizer strips accents.
    assert [text[s:e] for s, e in spans[:2]] == ["Naïve", "café"]
    assert all(0 <= s < e <= len(text) for s, e in spans)
    assert all(a[1] <= b[0] for a, b in itertools.pairwise(spans))
    assert TokenIndex(text, tokenizer).count(0, len(text)) == len(spans)


def test_real_semantic_chunking_separates_topics(model_dir) -> None:  # type: ignore[no-untyped-def]
    embedder = SentenceTransformerEmbedder("bge-small", model_dir)
    chunker = DocumentChunker(lambda: HuggingFaceTokenizer(model_dir), lambda: embedder)
    finance = (
        "Quarterly revenue increased by eighteen percent. Operating margins improved as costs "
        "fell. The board approved a higher dividend for shareholders."
    )
    biology = (
        "Mitochondria produce energy for the cell. Ribosomes assemble proteins from amino "
        "acids. The nucleus stores the genetic material."
    )
    document = view([h(1, "Notes"), p(finance), p(biology)])
    config = ChunkingConfig(strategy="semantic", semantic_buffer_size=0, min_chunk_size=1)
    chunks = chunker.chunk(document, config).chunks
    assert any(c.text.endswith("shareholders.") for c in chunks)  # a cut at the topic change
    assert not any("dividend" in c.text and "Mitochondria" in c.text for c in chunks)


def test_real_embeddings_retrieve_paraphrased_question(settings, model_dir) -> None:  # type: ignore[no-untyped-def]
    """End to end with bge-small: upload, index, then search with a paraphrase."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    real = settings.model_copy(update={"models": Settings(_env_file=None).models})  # type: ignore[call-arg]
    app = create_app(real)
    leave = (
        b"# Leave Policy\n\nEach employee is entitled to twenty five days of paid annual leave.\n"
    )
    security = b"# Security Policy\n\nLaptop disks must be encrypted. Passwords expire quarterly.\n"
    with TestClient(app) as client:
        kb = client.post("/api/v1/knowledge-bases", json={"name": "Real"}).json()
        client.post(
            f"/api/v1/knowledge-bases/{kb['id']}/documents",
            files=[
                ("files", ("leave.md", leave, "text/markdown")),
                ("files", ("security.md", security, "text/markdown")),
            ],
        )
        assert app.state.ingestion_worker.wait_until_idle(120)
        body = client.post(
            f"/api/v1/knowledge-bases/{kb['id']}/search",
            json={"query": "How much holiday time do staff get each year?", "top_k": 2},
        ).json()
    assert body["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert body["hits"][0]["filename"] == "leave.md"
    assert body["hits"][0]["score"] > body["hits"][1]["score"]


def test_real_cross_encoder_scores_relevance() -> None:
    from app.services.reranking.cross_encoder import CrossEncoderReranker

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    try:
        model_dir = local_model_dir(settings.retrieval.reranker_model, settings.models.hf_dir)
    except ModelNotAvailableError:
        pytest.skip("reranker model not downloaded")
    reranker = CrossEncoderReranker(settings.retrieval.reranker_model, model_dir)
    relevant, unrelated = reranker.score(
        "how often do passwords rotate",
        ["Passwords rotate every ninety days.", "Employees receive twenty five vacation days."],
    )
    assert relevant > 0.9 and unrelated < 0.01
    assert reranker.score("q", []) == []


def test_real_hybrid_search_handles_codes_and_paraphrases(settings, model_dir) -> None:  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    from app.main import create_app

    real = settings.model_copy(update={"models": Settings(_env_file=None).models})  # type: ignore[call-arg]
    app = create_app(real)
    handbook = (
        b"# Handbook\n\n## Hardware\n\nOrder replacement part XK-4471 for broken docking "
        b"stations.\n\n## Travel\n\nBook flights through the travel portal. Hotels are "
        b"reimbursed up to the policy limit.\n\n## Leave\n\nEach employee is entitled to "
        b"twenty five days of paid annual leave.\n"
    )
    with TestClient(app) as client:
        kb = client.post(
            "/api/v1/knowledge-bases",
            json={
                "name": "Real",
                "chunking": {
                    "chunk_size": 32,
                    "chunk_overlap": 0,
                    "min_chunk_size": 4,
                    "max_chunk_size": 64,
                },
            },
        ).json()
        client.post(
            f"/api/v1/knowledge-bases/{kb['id']}/documents",
            files=[("files", ("handbook.md", handbook, "text/markdown"))],
        )
        assert app.state.ingestion_worker.wait_until_idle(120)

        def hits(query: str) -> list[dict]:  # type: ignore[type-arg]
            body = client.post(
                f"/api/v1/knowledge-bases/{kb['id']}/search", json={"query": query, "top_k": 3}
            ).json()
            assert body["mode"] == "hybrid" and body["reranked"]
            return body["hits"]  # type: ignore[no-any-return]

        code = hits("XK-4471")[0]
        assert code["section_path"][-1] == "Hardware" and code["keyword_rank"] == 1

        # A paraphrase sharing almost no words still ranks first. Measured: the cross-encoder
        # gives paraphrases low *absolute* scores (~0.05 here, vs ~1.0 for the same question
        # in the document's wording) but still far above unrelated passages (~0.0).
        paraphrase = hits("How much holiday time do staff get each year?")
        assert paraphrase[0]["section_path"][-1] == "Leave"
        assert paraphrase[0]["rerank_score"] > 0.01
        assert all(h["rerank_score"] < paraphrase[0]["rerank_score"] / 10 for h in paraphrase[1:])

        off_topic = hits("What is the capital of France?")
        assert all(h["rerank_score"] < 0.01 for h in off_topic)  # the signal M5 will use
