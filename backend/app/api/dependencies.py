"""FastAPI dependencies that hand services from ``app.state`` to route handlers."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.services.chunking.service import ChunkingService
from app.services.conversations.service import ConversationService
from app.services.evaluation.service import EvaluationService
from app.services.generation.service import AnswerService
from app.services.ingestion.service import DocumentService
from app.services.knowledge_bases import KnowledgeBaseService
from app.services.observability.service import ObservabilityService
from app.services.retrieval.service import RetrievalService


def _document_service(request: Request) -> DocumentService:
    service: DocumentService = request.app.state.document_service
    return service


def _knowledge_base_service(request: Request) -> KnowledgeBaseService:
    service: KnowledgeBaseService = request.app.state.knowledge_base_service
    return service


DocumentServiceDep = Annotated[DocumentService, Depends(_document_service)]
KnowledgeBaseServiceDep = Annotated[KnowledgeBaseService, Depends(_knowledge_base_service)]


def _chunking_service(request: Request) -> ChunkingService:
    service: ChunkingService = request.app.state.chunking_service
    return service


ChunkingServiceDep = Annotated[ChunkingService, Depends(_chunking_service)]


def _retrieval_service(request: Request) -> RetrievalService:
    service: RetrievalService = request.app.state.retrieval_service
    return service


RetrievalServiceDep = Annotated[RetrievalService, Depends(_retrieval_service)]


def _answer_service(request: Request) -> AnswerService:
    service: AnswerService = request.app.state.answer_service
    return service


AnswerServiceDep = Annotated[AnswerService, Depends(_answer_service)]


def _conversation_service(request: Request) -> ConversationService:
    service: ConversationService = request.app.state.conversation_service
    return service


ConversationServiceDep = Annotated[ConversationService, Depends(_conversation_service)]


def _evaluation_service(request: Request) -> EvaluationService:
    service: EvaluationService = request.app.state.evaluation_service
    return service


EvaluationServiceDep = Annotated[EvaluationService, Depends(_evaluation_service)]


def _observability_service(request: Request) -> ObservabilityService:
    service: ObservabilityService = request.app.state.observability_service
    return service


ObservabilityServiceDep = Annotated[ObservabilityService, Depends(_observability_service)]
