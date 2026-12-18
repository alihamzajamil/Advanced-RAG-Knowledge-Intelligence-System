"""Service container: builds the application's components from settings.

Used by the API (``app.main``) and by the evaluation engine, so evaluations run exactly the
production pipeline. Model-backed components can be replaced (tests use fakes).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.database.migrations import ensure_schema_current
from app.database.session import create_db_engine, create_session_factory
from app.services.chunking.chunker import DocumentChunker
from app.services.chunking.service import ChunkingService
from app.services.conversations.service import ConversationService
from app.services.embeddings.base import Embedder
from app.services.embeddings.cache import CachedEmbedder
from app.services.embeddings.presets import resolve_prefixes
from app.services.embeddings.sentence_transformer import SentenceTransformerEmbedder
from app.services.generation.service import AnswerService
from app.services.indexing import ChunkIndexer
from app.services.ingestion.pipeline import ExtractionPipeline
from app.services.ingestion.service import DocumentService
from app.services.ingestion.storage import FileStorage
from app.services.ingestion.worker import IngestionWorker
from app.services.knowledge_bases import KnowledgeBaseService
from app.services.llm.client import LlamaServerClient, LLMClient
from app.services.models import local_model_dir
from app.services.observability.tracing import Tracer
from app.services.reranking.cross_encoder import CrossEncoderReranker, Reranker
from app.services.retrieval.keyword import KeywordIndex
from app.services.retrieval.service import RetrievalService
from app.services.text.tokenization import HuggingFaceTokenizer, Tokenizer
from app.services.vectorstore.qdrant import QdrantVectorStore


def lazy_embedder(settings: Settings) -> Callable[[], Embedder]:
    """Factory for the configured embedding model, created once on first use.

    The API starts without touching model files; a missing model becomes a clear
    ``model_not_available`` error on the first request or document that needs it.
    """
    embedder: Embedder | None = None
    lock = threading.Lock()

    def get() -> Embedder:
        nonlocal embedder
        with lock:
            if embedder is None:
                config = settings.embedding
                prefixes = resolve_prefixes(
                    config.model_name, config.query_prefix, config.passage_prefix
                )
                embedder = SentenceTransformerEmbedder(
                    config.model_name,
                    local_model_dir(config.model_name, settings.models.hf_dir),
                    batch_size=config.batch_size,
                    query_prefix=prefixes.query,
                    passage_prefix=prefixes.passage,
                )
            return embedder

    return get


def lazy_reranker(settings: Settings) -> Callable[[], Reranker]:
    """Factory for the configured cross-encoder (weights load on the first reranked search)."""

    def get() -> Reranker:
        config = settings.retrieval
        return CrossEncoderReranker(
            config.reranker_model,
            local_model_dir(config.reranker_model, settings.models.hf_dir),
            batch_size=config.rerank_batch_size,
        )

    return get


def build_chunker(settings: Settings, embedder: Callable[[], Embedder]) -> DocumentChunker:
    def model_tokenizer() -> Tokenizer:
        return HuggingFaceTokenizer(
            local_model_dir(settings.embedding.model_name, settings.models.hf_dir)
        )

    return DocumentChunker(model_tokenizer, embedder)


@dataclass
class Services:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    vector_store: QdrantVectorStore
    indexer: ChunkIndexer
    document_service: DocumentService
    knowledge_base_service: KnowledgeBaseService
    chunking_service: ChunkingService
    retrieval_service: RetrievalService
    answer_service: AnswerService
    conversation_service: ConversationService
    ingestion_worker: IngestionWorker
    llm: LLMClient
    embedder: Callable[[], Embedder]
    tracer: Tracer
    _own_llm: LlamaServerClient | None = None

    def start(self) -> None:
        """Start background processing and recover work interrupted by a shutdown."""
        self.conversation_service.recover_pending()
        self.ingestion_worker.start()
        self.document_service.recover_pending()

    def close(self) -> None:
        self.ingestion_worker.stop()
        if self._own_llm is not None:
            self._own_llm.close()
        self.vector_store.close()
        self.engine.dispose()


def build_services(
    settings: Settings,
    *,
    chunker: DocumentChunker | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    llm: LLMClient | None = None,
) -> Services:
    """Create every component; nothing runs until :meth:`Services.start`."""
    model_embedder: Callable[[], Embedder] = (
        (lambda: embedder) if embedder is not None else lazy_embedder(settings)
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(settings.database_url)
    ensure_schema_current(engine)
    session_factory = create_session_factory(engine)
    tracer = Tracer(session_factory, settings.observability)
    keyword_index = KeywordIndex(engine)
    keyword_index.ensure()

    storage = FileStorage(settings.uploads_dir)
    storage.ensure_dirs()
    vector_store = QdrantVectorStore(
        settings.vector_store,
        model_name=settings.embedding.model_name,
        local_path=settings.qdrant_path,
    )

    def indexing_embedder() -> Embedder:
        inner = model_embedder()
        if not settings.embedding.cache_enabled:
            return inner
        return CachedEmbedder(inner, session_factory)

    indexer = ChunkIndexer(indexing_embedder, vector_store, settings.embedding)
    document_chunker = chunker or build_chunker(settings, model_embedder)
    document_service = DocumentService(
        session_factory,
        storage,
        ExtractionPipeline(settings.ingestion),
        settings.ingestion,
        document_chunker,
        settings.chunking,
        indexer,
        tracer=tracer,
    )
    worker = IngestionWorker(document_service.process, threads=settings.ingestion.worker_threads)
    document_service.attach_worker(worker)
    retrieval_service = RetrievalService(
        session_factory,
        indexer,
        keyword_index,
        (lambda: reranker) if reranker is not None else lazy_reranker(settings),
        settings.retrieval,
        contextual_headers=settings.embedding.contextual_headers,
        tracer=tracer,
    )
    own_llm: LlamaServerClient | None = None
    llm_client: LLMClient
    if llm is None:
        llm_client = own_llm = LlamaServerClient(
            str(settings.llm.base_url), timeout_s=settings.llm.request_timeout_s
        )
    else:
        llm_client = llm
    answer_service = AnswerService(
        retrieval_service, llm_client, settings.generation, tracer=tracer
    )
    return Services(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        vector_store=vector_store,
        indexer=indexer,
        document_service=document_service,
        knowledge_base_service=KnowledgeBaseService(
            session_factory,
            storage,
            settings.chunking,
            vector_store,
            settings.embedding.model_name,
        ),
        chunking_service=ChunkingService(session_factory, document_chunker),
        retrieval_service=retrieval_service,
        answer_service=answer_service,
        conversation_service=ConversationService(
            session_factory,
            answer_service,
            llm_client,
            settings.conversations,
            busy_timeout_s=settings.llm.request_timeout_s * 3,
        ),
        ingestion_worker=worker,
        llm=llm_client,
        embedder=model_embedder,
        tracer=tracer,
        _own_llm=own_llm,
    )
