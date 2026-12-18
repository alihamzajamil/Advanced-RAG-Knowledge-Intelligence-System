"""Chunking through the HTTP API with the real worker (whitespace tokens, hashing embedder)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.chunking import words
from tests.documents import Line, make_pdf

pytestmark = pytest.mark.integration

API = "/api/v1"

MARKDOWN = (
    "# Guide\n\n"
    + words(40, "intro")
    + "\n\n## Setup\n\n"
    + words(40, "setup")
    + "\n\n## Usage\n\n"
    + words(40, "usage")
    + "\n"
).encode()

SMALL = {"chunk_size": 32, "chunk_overlap": 0, "min_chunk_size": 4, "max_chunk_size": 64}


def wait(app: FastAPI) -> None:
    assert app.state.ingestion_worker.wait_until_idle(15), "ingestion did not finish"


def create_kb(client: TestClient, **extra: Any) -> dict[str, Any]:
    response = client.post(f"{API}/knowledge-bases", json={"name": "Docs", **extra})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def upload(client: TestClient, app: FastAPI, kb_id: str, name: str, data: bytes) -> str:
    response = client.post(
        f"{API}/knowledge-bases/{kb_id}/documents",
        files=[("files", (name, data, "application/octet-stream"))],
    )
    assert response.status_code == 202, response.text
    wait(app)
    document_id: str = response.json()["documents"][0]["id"]
    return document_id


def chunks(client: TestClient, document_id: str) -> list[dict[str, Any]]:
    response = client.get(f"{API}/documents/{document_id}/chunks", params={"limit": 200})
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def test_processing_stores_structure_aware_chunks_with_default_settings(
    client: TestClient, app: FastAPI
) -> None:
    kb = create_kb(client)
    assert kb["chunking_is_default"] is True
    assert kb["chunking"]["strategy"] == "structure"
    document_id = upload(client, app, kb["id"], "guide.md", MARKDOWN)

    document = client.get(f"{API}/documents/{document_id}").json()
    assert document["status"] == "ready"
    assert document["chunking_config"] == kb["chunking"]
    items = chunks(client, document_id)
    assert document["chunk_count"] == len(items) == 3  # one per section: none is undersized
    assert [item["section_path"] for item in items] == [
        ["Guide"],
        ["Guide", "Setup"],
        ["Guide", "Usage"],
    ]
    pages = client.get(f"{API}/documents/{document_id}/pages").json()["items"]
    full_text = "\n\n".join(page["text"] for page in pages)
    for item in items:
        assert full_text[item["char_start"] : item["char_end"]] == item["text"]
        assert item["page_start"] is None  # Markdown has no pages; none are invented


def test_pdf_chunks_cite_physical_pages(client: TestClient, app: FastAPI) -> None:
    pdf = make_pdf(
        [
            [Line("Report", size=20), Line("Revenue grew by 18 percent this quarter.")],
            [Line("Costs", size=15), Line("Operating costs rose because of new hiring.")],
        ]
    )
    kb = create_kb(client, chunking=SMALL | {"strategy": "structure"})
    items = chunks(client, upload(client, app, kb["id"], "report.pdf", pdf))
    assert [(i["page_start"], i["page_end"], i["section_path"]) for i in items] == [
        (1, 1, ["Report"]),
        (2, 2, ["Report", "Costs"]),
    ]


def test_knowledge_base_chunking_settings_are_applied(client: TestClient, app: FastAPI) -> None:
    kb = create_kb(client, chunking=SMALL | {"strategy": "fixed", "chunk_overlap": 8})
    assert kb["chunking_is_default"] is False
    items = chunks(client, upload(client, app, kb["id"], "guide.md", MARKDOWN))
    assert all(item["token_count"] <= 32 for item in items)
    assert items[0]["token_count"] == 32
    assert items[0]["text"].split()[-8:] == items[1]["text"].split()[:8]


def test_changing_settings_marks_documents_stale_until_reprocessed(
    client: TestClient, app: FastAPI
) -> None:
    kb = create_kb(client)
    document_id = upload(client, app, kb["id"], "guide.md", MARKDOWN)
    before = chunks(client, document_id)

    updated = client.patch(
        f"{API}/knowledge-bases/{kb['id']}", json={"chunking": SMALL | {"strategy": "fixed"}}
    ).json()
    assert updated["stale_document_count"] == 1
    assert chunks(client, document_id) == before  # nothing changes until reprocessing

    response = client.post(f"{API}/knowledge-bases/{kb['id']}/reprocess")
    assert response.status_code == 202
    assert response.json() == {"queued_document_ids": [document_id]}
    wait(app)
    assert client.get(f"{API}/knowledge-bases/{kb['id']}").json()["stale_document_count"] == 0
    after = chunks(client, document_id)
    assert after != before and all(item["token_count"] <= 32 for item in after)

    # Only stale documents are queued by default; nothing is stale now.
    again = client.post(f"{API}/knowledge-bases/{kb['id']}/reprocess").json()
    assert again == {"queued_document_ids": []}
    everything = client.post(
        f"{API}/knowledge-bases/{kb['id']}/reprocess", params={"only_stale": "false"}
    ).json()
    assert everything == {"queued_document_ids": [document_id]}
    wait(app)

    reset = client.patch(f"{API}/knowledge-bases/{kb['id']}", json={"chunking": None}).json()
    assert reset["chunking_is_default"] is True
    assert reset["stale_document_count"] == 1


def test_patch_without_chunking_keeps_settings(client: TestClient) -> None:
    kb = create_kb(client, chunking=SMALL)
    updated = client.patch(f"{API}/knowledge-bases/{kb['id']}", json={"description": "x"}).json()
    assert updated["chunking"] == kb["chunking"]


def test_preview_and_compare_store_nothing(client: TestClient, app: FastAPI) -> None:
    kb = create_kb(client)
    document_id = upload(client, app, kb["id"], "guide.md", MARKDOWN)
    stored = chunks(client, document_id)

    preview = client.post(
        f"{API}/documents/{document_id}/chunking/preview",
        json={"config": SMALL | {"strategy": "recursive"}, "max_chunks": 2},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["tokenizer"] == "words"
    assert body["stats"]["chunk_count"] > 2 and len(body["chunks"]) == 2
    assert body["stats"]["coverage"] == 1.0

    configs = [SMALL | {"strategy": s} for s in ("fixed", "recursive", "semantic", "structure")]
    compare = client.post(
        f"{API}/documents/{document_id}/chunking/compare", json={"configs": configs}
    )
    assert compare.status_code == 200, compare.text
    results = {r["config"]["strategy"]: r["stats"] for r in compare.json()["results"]}
    assert set(results) == {"fixed", "recursive", "semantic", "structure"}
    assert results["structure"]["multi_section_count"] == 0
    assert (
        results["fixed"]["sentence_boundary_rate"] < results["structure"]["sentence_boundary_rate"]
    )

    assert chunks(client, document_id) == stored


@pytest.mark.parametrize(
    "body",
    [
        {"configs": []},
        {"configs": [SMALL] * 7},
        {"configs": [SMALL | {"chunk_overlap": 32}]},
        {"configs": [SMALL | {"strategy": "magic"}]},
    ],
)
def test_compare_validates_input(client: TestClient, app: FastAPI, body: dict[str, Any]) -> None:
    kb = create_kb(client)
    document_id = upload(client, app, kb["id"], "guide.md", MARKDOWN)
    response = client.post(f"{API}/documents/{document_id}/chunking/compare", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_invalid_knowledge_base_chunking_is_rejected(client: TestClient) -> None:
    response = client.post(
        f"{API}/knowledge-bases", json={"name": "Bad", "chunking": {"chunk_size": 5}}
    )
    assert response.status_code == 422


def test_preview_requires_a_processed_document(client: TestClient, app: FastAPI) -> None:
    kb = create_kb(client)
    failed_id = upload(client, app, kb["id"], "blank.txt", b"   \n  ")
    response = client.post(f"{API}/documents/{failed_id}/chunking/preview", json={"config": SMALL})
    assert response.status_code == 409
    missing = client.get(f"{API}/documents/does-not-exist/chunks")
    assert missing.status_code == 404


def test_deleting_document_deletes_its_chunks(client: TestClient, app: FastAPI) -> None:
    kb = create_kb(client)
    document_id = upload(client, app, kb["id"], "guide.md", MARKDOWN)
    assert chunks(client, document_id)
    assert client.delete(f"{API}/documents/{document_id}").status_code == 204
    with app.state.session_factory() as session:
        from sqlalchemy import func, select

        from app.models.document import Chunk

        assert session.scalar(select(func.count(Chunk.id))) == 0
