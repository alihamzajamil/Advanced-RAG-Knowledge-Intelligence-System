"""FastAPI dependencies that hand services from ``app.state`` to route handlers."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.services.ingestion.service import DocumentService
from app.services.knowledge_bases import KnowledgeBaseService


def _document_service(request: Request) -> DocumentService:
    service: DocumentService = request.app.state.document_service
    return service


def _knowledge_base_service(request: Request) -> KnowledgeBaseService:
    service: KnowledgeBaseService = request.app.state.knowledge_base_service
    return service


DocumentServiceDep = Annotated[DocumentService, Depends(_document_service)]
KnowledgeBaseServiceDep = Annotated[KnowledgeBaseService, Depends(_knowledge_base_service)]
