"""Knowledge base management."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.services.ingestion.storage import FileStorage

logger = get_logger(__name__)


@dataclass(frozen=True)
class KnowledgeBaseSummary:
    knowledge_base: KnowledgeBase
    document_count: int


class KnowledgeBaseService:
    def __init__(self, session_factory: sessionmaker[Session], storage: FileStorage) -> None:
        self._sessions = session_factory
        self._storage = storage

    def create(self, name: str, description: str) -> KnowledgeBaseSummary:
        with self._sessions() as session:
            self._ensure_name_available(session, name)
            knowledge_base = KnowledgeBase(name=name, description=description)
            session.add(knowledge_base)
            session.commit()
            logger.info("knowledge_base.created", knowledge_base_id=knowledge_base.id)
            return KnowledgeBaseSummary(knowledge_base, 0)

    def list_all(self) -> Sequence[KnowledgeBaseSummary]:
        with self._sessions() as session:
            rows = session.execute(
                select(KnowledgeBase, func.count(Document.id))
                .outerjoin(Document, Document.knowledge_base_id == KnowledgeBase.id)
                .group_by(KnowledgeBase.id)
                .order_by(KnowledgeBase.created_at)
            ).all()
            return [KnowledgeBaseSummary(kb, count) for kb, count in rows]

    def get(self, knowledge_base_id: str) -> KnowledgeBaseSummary:
        with self._sessions() as session:
            knowledge_base = self._load(session, knowledge_base_id)
            return KnowledgeBaseSummary(knowledge_base, self._count(session, knowledge_base_id))

    def update(
        self, knowledge_base_id: str, *, name: str | None, description: str | None
    ) -> KnowledgeBaseSummary:
        with self._sessions() as session:
            knowledge_base = self._load(session, knowledge_base_id)
            if name is not None and name != knowledge_base.name:
                self._ensure_name_available(session, name, exclude_id=knowledge_base_id)
                knowledge_base.name = name
            if description is not None:
                knowledge_base.description = description
            session.commit()
            return KnowledgeBaseSummary(knowledge_base, self._count(session, knowledge_base_id))

    def delete(self, knowledge_base_id: str) -> None:
        """Delete a knowledge base, its documents (database cascade) and their stored files."""
        with self._sessions() as session:
            session.delete(self._load(session, knowledge_base_id))
            session.commit()
        self._storage.delete_collection(knowledge_base_id)
        logger.info("knowledge_base.deleted", knowledge_base_id=knowledge_base_id)

    @staticmethod
    def _load(session: Session, knowledge_base_id: str) -> KnowledgeBase:
        knowledge_base = session.get(KnowledgeBase, knowledge_base_id)
        if knowledge_base is None:
            raise NotFoundError("Knowledge base not found.", details={"id": knowledge_base_id})
        return knowledge_base

    @staticmethod
    def _count(session: Session, knowledge_base_id: str) -> int:
        return (
            session.scalar(
                select(func.count(Document.id)).where(
                    Document.knowledge_base_id == knowledge_base_id
                )
            )
            or 0
        )

    @staticmethod
    def _ensure_name_available(
        session: Session, name: str, *, exclude_id: str | None = None
    ) -> None:
        query = select(KnowledgeBase.id).where(func.lower(KnowledgeBase.name) == name.lower())
        if exclude_id is not None:
            query = query.where(KnowledgeBase.id != exclude_id)
        if session.scalar(query) is not None:
            raise ConflictError(f"A knowledge base named '{name}' already exists.")
