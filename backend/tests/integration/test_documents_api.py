"""End-to-end ingestion through the HTTP API with the real background worker."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.core.config import IngestionSettings, Settings
from app.models.document import Document, DocumentStatus
from tests.documents import Line, make_docx, make_pdf
from tests.fakes import create_test_app

pytestmark = pytest.mark.integration

API = "/api/v1"

PDF = make_pdf(
    [
        [Line("Quarterly Report", size=20), Line("Revenue grew by 18 percent this quarter.")],
        [Line("Costs", size=15), Line("Operating costs rose because of new hiring.")],
        [Line("Outlook", size=15), Line("Margins should stabilise next year.")],
    ],
    header="ACME - Internal",
    footer_page_numbers=True,
)
DOCX = make_docx(headings=[(1, "Leave Policy")], paragraphs=["Employees get 25 days."])
MARKDOWN = b"# Guide\n\nRun the installer.\n"


def wait(app: FastAPI) -> None:
    assert app.state.ingestion_worker.wait_until_idle(15), "ingestion did not finish"


def create_kb(client: TestClient, name: str = "Finance") -> dict[str, Any]:
    response = client.post(f"{API}/knowledge-bases", json={"name": name, "description": "docs"})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def upload(client: TestClient, kb_id: str, *files: tuple[str, bytes]) -> tuple[int, dict[str, Any]]:
    response = client.post(
        f"{API}/knowledge-bases/{kb_id}/documents",
        files=[("files", (name, data, "application/octet-stream")) for name, data in files],
    )
    return response.status_code, response.json()


@pytest.fixture
def kb(client: TestClient) -> dict[str, Any]:
    return create_kb(client)


# --- knowledge bases --------------------------------------------------------------------------


def test_knowledge_base_crud(client: TestClient) -> None:
    created = create_kb(client, "  Legal  ")
    assert created["name"] == "Legal"
    assert created["document_count"] == 0
    assert created["created_at"].endswith("Z") or "+00:00" in created["created_at"]

    kb_id = created["id"]
    assert client.get(f"{API}/knowledge-bases/{kb_id}").json()["name"] == "Legal"
    assert [kb["id"] for kb in client.get(f"{API}/knowledge-bases").json()] == [kb_id]

    updated = client.patch(f"{API}/knowledge-bases/{kb_id}", json={"description": "contracts"})
    assert updated.status_code == 200
    assert updated.json()["description"] == "contracts"
    assert updated.json()["name"] == "Legal"

    assert client.delete(f"{API}/knowledge-bases/{kb_id}").status_code == 204
    assert client.get(f"{API}/knowledge-bases/{kb_id}").status_code == 404


def test_knowledge_base_names_are_unique_case_insensitively(client: TestClient) -> None:
    create_kb(client, "Finance")
    response = client.post(f"{API}/knowledge-bases", json={"name": "finance"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_rename_to_existing_name_conflicts(client: TestClient) -> None:
    create_kb(client, "A")
    second = create_kb(client, "B")
    response = client.patch(f"{API}/knowledge-bases/{second['id']}", json={"name": "a"})
    assert response.status_code == 409


@pytest.mark.parametrize("payload", [{"name": ""}, {"name": "   "}, {"name": "x" * 101}, {}])
def test_knowledge_base_validation(client: TestClient, payload: dict[str, str]) -> None:
    response = client.post(f"{API}/knowledge-bases", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


# --- upload and processing --------------------------------------------------------------------


def test_upload_multiple_documents_and_process(
    app: FastAPI, client: TestClient, kb: dict[str, Any]
) -> None:
    status_code, body = upload(
        client, kb["id"], ("report.pdf", PDF), ("policy.docx", DOCX), ("guide.md", MARKDOWN)
    )
    assert status_code == 202
    assert body["rejected"] == []
    assert [doc["status"] for doc in body["documents"]] == ["queued"] * 3
    wait(app)

    documents = client.get(f"{API}/knowledge-bases/{kb['id']}/documents").json()
    by_name = {doc["filename"]: doc for doc in documents}
    assert {doc["status"] for doc in documents} == {"ready"}

    pdf = by_name["report.pdf"]
    assert pdf["format"] == "pdf"
    assert pdf["page_count"] == 3
    assert pdf["title"] == "Quarterly Report"
    assert pdf["processing_ms"] is not None
    assert pdf["processed_at"] is not None
    assert pdf["error_message"] is None
    assert by_name["policy.docx"]["page_count"] == 1
    assert by_name["guide.md"]["title"] == "Guide"
    assert client.get(f"{API}/knowledge-bases/{kb['id']}").json()["document_count"] == 3


def test_pages_endpoint_returns_page_numbers_offsets_and_structure(
    app: FastAPI, client: TestClient, kb: dict[str, Any]
) -> None:
    _, body = upload(client, kb["id"], ("report.pdf", PDF))
    wait(app)
    doc_id = body["documents"][0]["id"]

    pages = client.get(f"{API}/documents/{doc_id}/pages").json()
    assert pages["total"] == 3
    first, second, _third = pages["items"]
    assert (first["page_number"], second["page_number"]) == (1, 2)
    assert second["char_start"] == len(first["text"]) + 2
    assert "ACME" not in first["text"] and "Page 1" not in first["text"]

    heading = first["blocks"][0]
    assert heading == {"kind": "heading", "level": 1, "start": 0, "end": len("Quarterly Report")}
    for page in pages["items"]:
        for block in page["blocks"]:
            assert page["text"][block["start"] : block["end"]].strip()

    paged = client.get(f"{API}/documents/{doc_id}/pages", params={"offset": 1, "limit": 1}).json()
    assert [p["page_number"] for p in paged["items"]] == [2]


def test_unpaginated_formats_have_no_page_numbers(
    app: FastAPI, client: TestClient, kb: dict[str, Any]
) -> None:
    _, body = upload(client, kb["id"], ("policy.docx", DOCX))
    wait(app)
    pages = client.get(f"{API}/documents/{body['documents'][0]['id']}/pages").json()
    assert [page["page_number"] for page in pages["items"]] == [None]


def test_invalid_files_are_rejected_individually(
    app: FastAPI, client: TestClient, kb: dict[str, Any]
) -> None:
    status_code, body = upload(
        client,
        kb["id"],
        ("good.md", MARKDOWN),
        ("virus.exe", b"MZ..."),
        ("fake.pdf", b"not a pdf at all"),
        ("empty.txt", b""),
    )
    assert status_code == 202
    assert [doc["filename"] for doc in body["documents"]] == ["good.md"]
    assert [(r["filename"], r["code"]) for r in body["rejected"]] == [
        ("virus.exe", "unsupported_file_type"),
        ("fake.pdf", "content_mismatch"),
        ("empty.txt", "empty_file"),
    ]
    wait(app)


def test_all_files_rejected_returns_422(client: TestClient, kb: dict[str, Any]) -> None:
    status_code, body = upload(client, kb["id"], ("a.exe", b"x"))
    assert status_code == 422
    assert body["error"]["code"] == "no_valid_files"
    assert body["error"]["details"][0]["code"] == "unsupported_file_type"


def test_duplicate_content_is_rejected(
    app: FastAPI, client: TestClient, kb: dict[str, Any]
) -> None:
    upload(client, kb["id"], ("guide.md", MARKDOWN))
    status_code, body = upload(client, kb["id"], ("copy.md", MARKDOWN))
    assert status_code == 422
    assert body["error"]["details"][0]["code"] == "duplicate_document"

    other_kb = create_kb(client, "Other")
    status_code, _ = upload(client, other_kb["id"], ("guide.md", MARKDOWN))
    assert status_code == 202  # same file is allowed in a different knowledge base
    wait(app)


def test_upload_to_missing_knowledge_base_is_404(client: TestClient) -> None:
    status_code, body = upload(client, "doesnotexist", ("a.md", MARKDOWN))
    assert status_code == 404
    assert body["error"]["code"] == "not_found"


def test_filename_is_sanitized_and_storage_uses_generated_names(
    app: FastAPI, client: TestClient, kb: dict[str, Any], settings: Settings
) -> None:
    _, body = upload(client, kb["id"], ("../../evil/notes.md", MARKDOWN))
    wait(app)
    document = body["documents"][0]
    assert document["filename"] == "notes.md"
    stored = list((settings.uploads_dir / kb["id"]).iterdir())
    assert [path.name for path in stored] == [f"{document['id']}.md"]


def test_failed_processing_is_reported(
    app: FastAPI, client: TestClient, kb: dict[str, Any]
) -> None:
    scanned = make_pdf([], image_only_pages=2)
    _, body = upload(client, kb["id"], ("scan.pdf", scanned))
    wait(app)
    document = client.get(f"{API}/documents/{body['documents'][0]['id']}").json()
    assert document["status"] == "failed"
    assert document["error_code"] == "no_text"
    assert "OCR is not supported" in document["error_message"]

    failed = client.get(
        f"{API}/knowledge-bases/{kb['id']}/documents", params={"status": "failed"}
    ).json()
    assert [doc["id"] for doc in failed] == [document["id"]]


# --- lifecycle --------------------------------------------------------------------------------


def test_reprocess_document(app: FastAPI, client: TestClient, kb: dict[str, Any]) -> None:
    _, body = upload(client, kb["id"], ("report.pdf", PDF))
    wait(app)
    doc_id = body["documents"][0]["id"]
    first_processed = client.get(f"{API}/documents/{doc_id}").json()["processed_at"]

    response = client.post(f"{API}/documents/{doc_id}/reprocess")
    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    wait(app)

    document = client.get(f"{API}/documents/{doc_id}").json()
    assert document["status"] == "ready"
    assert document["processed_at"] > first_processed
    assert client.get(f"{API}/documents/{doc_id}/pages").json()["total"] == 3  # replaced


def test_reprocess_while_queued_conflicts(
    app: FastAPI, client: TestClient, kb: dict[str, Any]
) -> None:
    _, body = upload(client, kb["id"], ("guide.md", MARKDOWN))
    wait(app)
    doc_id = body["documents"][0]["id"]
    with app.state.session_factory() as session:
        session.execute(
            update(Document).where(Document.id == doc_id).values(status=DocumentStatus.PROCESSING)
        )
        session.commit()
    response = client.post(f"{API}/documents/{doc_id}/reprocess")
    assert response.status_code == 409
    assert response.json()["error"]["details"] == {"status": "processing"}


def test_delete_document_removes_pages_and_file(
    app: FastAPI, client: TestClient, kb: dict[str, Any], settings: Settings
) -> None:
    _, body = upload(client, kb["id"], ("report.pdf", PDF))
    wait(app)
    doc_id = body["documents"][0]["id"]
    stored = settings.uploads_dir / kb["id"] / f"{doc_id}.pdf"
    assert stored.exists()

    assert client.delete(f"{API}/documents/{doc_id}").status_code == 204
    assert client.get(f"{API}/documents/{doc_id}").status_code == 404
    assert client.get(f"{API}/documents/{doc_id}/pages").status_code == 404
    assert not stored.exists()
    assert client.delete(f"{API}/documents/{doc_id}").status_code == 404


def test_delete_knowledge_base_cascades(
    app: FastAPI, client: TestClient, kb: dict[str, Any], settings: Settings
) -> None:
    _, body = upload(client, kb["id"], ("report.pdf", PDF), ("guide.md", MARKDOWN))
    wait(app)
    assert client.delete(f"{API}/knowledge-bases/{kb['id']}").status_code == 204
    for document in body["documents"]:
        assert client.get(f"{API}/documents/{document['id']}").status_code == 404
    assert not (settings.uploads_dir / kb["id"]).exists()


def test_too_many_files_rejected(settings: Settings) -> None:
    limited = settings.model_copy(update={"ingestion": IngestionSettings(max_files_per_upload=2)})
    with TestClient(create_test_app(limited)) as client:
        kb = create_kb(client)
        files = [(f"{i}.md", f"# Doc {i}".encode()) for i in range(3)]
        status_code, body = upload(client, kb["id"], *files)
    assert status_code == 413
    assert body["error"]["code"] == "too_many_files"


def test_pending_documents_are_recovered_on_startup(settings: Settings) -> None:
    """Documents left queued or mid-processing by a shutdown are processed at next startup."""
    first_app = create_test_app(settings)
    with TestClient(first_app) as client:
        kb = create_kb(client)
        _, body = upload(client, kb["id"], ("guide.md", MARKDOWN), ("report.pdf", PDF))
        wait(first_app)
        ids = [doc["id"] for doc in body["documents"]]
        with first_app.state.session_factory() as session:
            session.execute(update(Document).where(Document.id == ids[0]).values(status="queued"))
            session.execute(
                update(Document).where(Document.id == ids[1]).values(status="processing")
            )
            session.commit()

    second_app = create_test_app(settings)
    with TestClient(second_app) as client:
        wait(second_app)
        statuses = {
            doc_id: client.get(f"{API}/documents/{doc_id}").json()["status"] for doc_id in ids
        }
    assert statuses == {ids[0]: "ready", ids[1]: "ready"}


@pytest.fixture
def large_upload_client(settings: Settings, tmp_path: Path) -> Iterator[TestClient]:
    limited = settings.model_copy(update={"ingestion": IngestionSettings(max_upload_mb=0.01)})
    with TestClient(create_test_app(limited)) as client:
        yield client


def test_oversized_upload_rejected_without_storing(
    large_upload_client: TestClient, settings: Settings
) -> None:
    kb = create_kb(large_upload_client)
    status_code, body = upload(large_upload_client, kb["id"], ("big.txt", b"x" * 20_000))
    assert status_code == 422
    assert body["error"]["details"][0]["code"] == "file_too_large"
    assert not (settings.uploads_dir / kb["id"]).exists()
    assert list((settings.uploads_dir / ".staging").iterdir()) == []
