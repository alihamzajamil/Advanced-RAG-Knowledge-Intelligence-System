"""Knowledge base management."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import ChunkingConfig
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.models.document import Document, DocumentStatus
from app.models.knowledge_base import KnowledgeBase
from app.services.indexing import INDEX_VERSION
from app.services.ingestion.storage import FileStorage
from app.services.vectorstore.qdrant import QdrantVectorStore

logger = get_logger(__name__)


@dataclass(frozen=True)
class KnowledgeBaseSummary:
    knowledge_base: KnowledgeBase
    document_count: int
    chunking: ChunkingConfig  # effective: the KB's own settings or the server default
    stale_document_count: int  # ready documents built with other settings or embedding model
    embedding_model: str
    indexed_chunk_count: int | None  # vectors in the index; None if the store is unavailable


def stale_document_ids(
    session: Session, knowledge_base_id: str, chunking: ChunkingConfig, embedding_model: str
) -> list[str]:
    """Ready documents built with other chunking settings, another embedding model or an
    older embedding-input format (``INDEX_VERSION``)."""
    expected = chunking.model_dump()
    rows = session.execute(
        select(
            Document.id,
            Document.chunking_config,
            Document.embedding_model,
            Document.processing_stats,
        ).where(
            Document.knowledge_base_id == knowledge_base_id,
            Document.status == DocumentStatus.READY,
        )
    ).all()
    return [
        document_id
        for document_id, used_chunking, used_model, stats in rows
        if used_chunking != expected
        or used_model != embedding_model
        or (stats or {}).get("index_version") != INDEX_VERSION
    ]


class KnowledgeBaseService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        storage: FileStorage,
        default_chunking: ChunkingConfig,
        vector_store: QdrantVectorStore,
        embedding_model: str,
    ) -> None:
        self._sessions = session_factory
        self._storage = storage
        self._default_chunking = default_chunking
        self._vectors = vector_store
        self._embedding_model = embedding_model

    def effective_chunking(self, knowledge_base: KnowledgeBase) -> ChunkingConfig:
        stored = knowledge_base.chunking_config
        return ChunkingConfig.model_validate(stored) if stored else self._default_chunking

    def create(
        self, name: str, description: str, chunking: ChunkingConfig | None = None
    ) -> KnowledgeBaseSummary:
        with self._sessions() as session:
            self._ensure_name_available(session, name)
            knowledge_base = KnowledgeBase(
                name=name,
                description=description,
                chunking_config=chunking.model_dump() if chunking else None,
            )
            session.add(knowledge_base)
            session.commit()
            logger.info("knowledge_base.created", knowledge_base_id=knowledge_base.id)
            return self._summary(session, knowledge_base)

    def list_all(self) -> Sequence[KnowledgeBaseSummary]:
        with self._sessions() as session:
            knowledge_bases = session.scalars(
                select(KnowledgeBase).order_by(KnowledgeBase.created_at)
            )
            return [self._summary(session, kb) for kb in knowledge_bases]

    def get(self, knowledge_base_id: str) -> KnowledgeBaseSummary:
        with self._sessions() as session:
            return self._summary(session, self._load(session, knowledge_base_id))

    def update(
        self,
        knowledge_base_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        chunking: ChunkingConfig | None = None,
        reset_chunking: bool = False,
    ) -> KnowledgeBaseSummary:
        """Update fields that are given. ``reset_chunking`` reverts to the server default.

        Changing chunking does not touch existing chunks: affected documents are reported as
        stale until the knowledge base is reprocessed.
        """
        with self._sessions() as session:
            knowledge_base = self._load(session, knowledge_base_id)
            if name is not None and name != knowledge_base.name:
                self._ensure_name_available(session, name, exclude_id=knowledge_base_id)
                knowledge_base.name = name
            if description is not None:
                knowledge_base.description = description
            if reset_chunking:
                knowledge_base.chunking_config = None
            elif chunking is not None:
                knowledge_base.chunking_config = chunking.model_dump()
            session.commit()
            return self._summary(session, knowledge_base)

    def _summary(self, session: Session, knowledge_base: KnowledgeBase) -> KnowledgeBaseSummary:
        chunking = self.effective_chunking(knowledge_base)
        return KnowledgeBaseSummary(
            knowledge_base=knowledge_base,
            document_count=self._count(session, knowledge_base.id),
            chunking=chunking,
            stale_document_count=len(
                stale_document_ids(session, knowledge_base.id, chunking, self._embedding_model)
            ),
            embedding_model=self._embedding_model,
            indexed_chunk_count=self._indexed_count(knowledge_base.id),
        )

    def _indexed_count(self, knowledge_base_id: str) -> int | None:
        try:
            return self._vectors.count(knowledge_base_id=knowledge_base_id)
        except AppError:
            return None

    def delete(self, knowledge_base_id: str) -> None:
        """Delete a knowledge base, its documents (database cascade) and their stored files."""
        with self._sessions() as session:
            session.delete(self._load(session, knowledge_base_id))
            session.commit()
        self._storage.delete_collection(knowledge_base_id)
        try:
            self._vectors.delete_knowledge_base(knowledge_base_id)
        except AppError as exc:  # orphan vectors are ignored by search; logged for cleanup
            logger.warning(
                "vector_store.cleanup_failed", knowledge_base_id=knowledge_base_id, reason=exc.code
            )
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
