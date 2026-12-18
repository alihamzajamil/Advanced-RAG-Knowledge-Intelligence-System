"""Knowledge base and document endpoints.

Handlers are synchronous (``def``) on purpose: services use blocking SQLAlchemy and file I/O,
and FastAPI runs sync handlers in a thread pool instead of blocking the event loop.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Query, Response, UploadFile, status

from app.api.dependencies import DocumentServiceDep, KnowledgeBaseServiceDep
from app.core.errors import AppError
from app.models.document import DocumentStatus
from app.schemas.documents import (
    DocumentRead,
    KnowledgeBaseCreate,
    KnowledgeBaseRead,
    KnowledgeBaseUpdate,
    PageList,
    PageRead,
    RejectedFile,
    ReprocessResponse,
    UploadResponse,
)
from app.services.ingestion.service import IncomingFile
from app.services.knowledge_bases import KnowledgeBaseSummary

router = APIRouter(tags=["knowledge bases"])


class NoValidFilesError(AppError):
    status_code = 422
    code = "no_valid_files"


def _kb_read(summary: KnowledgeBaseSummary) -> KnowledgeBaseRead:
    kb = summary.knowledge_base
    return KnowledgeBaseRead(
        id=kb.id,
        name=kb.name,
        description=kb.description,
        document_count=summary.document_count,
        chunking=summary.chunking,
        chunking_is_default=kb.chunking_config is None,
        stale_document_count=summary.stale_document_count,
        embedding_model=summary.embedding_model,
        indexed_chunk_count=summary.indexed_chunk_count,
        created_at=kb.created_at,
        updated_at=kb.updated_at,
    )


# --- knowledge bases --------------------------------------------------------------------------


@router.post(
    "/knowledge-bases", response_model=KnowledgeBaseRead, status_code=status.HTTP_201_CREATED
)
def create_knowledge_base(
    body: KnowledgeBaseCreate, service: KnowledgeBaseServiceDep
) -> KnowledgeBaseRead:
    return _kb_read(service.create(body.name, body.description, body.chunking))


@router.get("/knowledge-bases", response_model=list[KnowledgeBaseRead])
def list_knowledge_bases(service: KnowledgeBaseServiceDep) -> list[KnowledgeBaseRead]:
    return [_kb_read(summary) for summary in service.list_all()]


@router.get("/knowledge-bases/{knowledge_base_id}", response_model=KnowledgeBaseRead)
def get_knowledge_base(
    knowledge_base_id: str, service: KnowledgeBaseServiceDep
) -> KnowledgeBaseRead:
    return _kb_read(service.get(knowledge_base_id))


@router.patch("/knowledge-bases/{knowledge_base_id}", response_model=KnowledgeBaseRead)
def update_knowledge_base(
    knowledge_base_id: str, body: KnowledgeBaseUpdate, service: KnowledgeBaseServiceDep
) -> KnowledgeBaseRead:
    return _kb_read(
        service.update(
            knowledge_base_id,
            name=body.name,
            description=body.description,
            chunking=body.chunking,
            reset_chunking="chunking" in body.model_fields_set and body.chunking is None,
        )
    )


@router.delete("/knowledge-bases/{knowledge_base_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_knowledge_base(knowledge_base_id: str, service: KnowledgeBaseServiceDep) -> Response:
    service.delete(knowledge_base_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/knowledge-bases/{knowledge_base_id}/reprocess",
    response_model=ReprocessResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Re-run processing (extraction and chunking) for a knowledge base",
    description=(
        "By default only stale documents (chunked with settings other than the knowledge "
        "base's current ones) are queued; `only_stale=false` queues every ready or failed one."
    ),
)
def reprocess_knowledge_base(
    knowledge_base_id: str,
    service: DocumentServiceDep,
    only_stale: bool = True,
) -> ReprocessResponse:
    return ReprocessResponse(
        queued_document_ids=service.reprocess_knowledge_base(
            knowledge_base_id, only_stale=only_stale
        )
    )


# --- documents ----------------------------------------------------------------------------


@router.post(
    "/knowledge-bases/{knowledge_base_id}/documents",
    response_model=UploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload one or more documents",
    description=(
        "Each file is validated independently. Valid files are stored and queued for "
        "processing (poll the document's `status`); invalid ones are listed in `rejected`. "
        "Returns 422 `no_valid_files` when every file is rejected."
    ),
)
def upload_documents(
    knowledge_base_id: str,
    files: Annotated[list[UploadFile], File(description="PDF, DOCX, TXT or Markdown files")],
    service: DocumentServiceDep,
) -> UploadResponse:
    result = service.upload(
        knowledge_base_id, [IncomingFile(upload.filename, upload.file) for upload in files]
    )
    rejected = [
        RejectedFile(filename=r.filename, code=r.code, message=r.message) for r in result.rejected
    ]
    if not result.accepted:
        raise NoValidFilesError(
            "None of the uploaded files could be accepted.",
            details=[item.model_dump() for item in rejected],
        )
    return UploadResponse(
        documents=[DocumentRead.model_validate(doc) for doc in result.accepted], rejected=rejected
    )


@router.get("/knowledge-bases/{knowledge_base_id}/documents", response_model=list[DocumentRead])
def list_documents(
    knowledge_base_id: str,
    service: DocumentServiceDep,
    status_filter: Annotated[DocumentStatus | None, Query(alias="status")] = None,
) -> list[DocumentRead]:
    return [
        DocumentRead.model_validate(doc)
        for doc in service.list_documents(knowledge_base_id, status_filter)
    ]


@router.get("/documents/{document_id}", response_model=DocumentRead, tags=["documents"])
def get_document(document_id: str, service: DocumentServiceDep) -> DocumentRead:
    return DocumentRead.model_validate(service.get(document_id))


@router.get("/documents/{document_id}/pages", response_model=PageList, tags=["documents"])
def get_document_pages(
    document_id: str,
    service: DocumentServiceDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PageList:
    pages, total = service.pages(document_id, offset=offset, limit=limit)
    return PageList(
        items=[PageRead.model_validate(page) for page in pages],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=DocumentRead,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["documents"],
)
def reprocess_document(document_id: str, service: DocumentServiceDep) -> DocumentRead:
    return DocumentRead.model_validate(service.reprocess(document_id))


@router.delete(
    "/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["documents"]
)
def delete_document(document_id: str, service: DocumentServiceDep) -> Response:
    service.delete(document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
