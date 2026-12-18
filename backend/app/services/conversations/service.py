"""Conversation persistence and turn handling.

A turn: load recent history → rewrite a follow-up into a standalone question (LLM, only when
needed) → prepare the answer (retrieval, evidence) → store the user message and a *pending*
assistant message → stream the answer → store the answer snapshot (or the failure).

Only one turn per conversation runs at a time: a pending assistant message marks the
conversation busy. Pending messages left by a shutdown are marked failed at startup.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from itertools import pairwise
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.core.config import ConversationSettings, GenerationSettings, RetrievalMode, RewriteMode
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.database.types import utcnow
from app.models.conversation import Conversation, Message
from app.models.knowledge_base import KnowledgeBase
from app.services.conversations.rewrite import Exchange, Rewrite, rewrite_question
from app.services.generation.service import AnswerService, PreparedAnswer
from app.services.llm.client import LLMClient

logger = get_logger(__name__)

DEFAULT_TITLE = "New conversation"
_TITLE_CHARS = 80

PENDING, ANSWERED, REFUSED, FAILED = "pending", "answered", "refused", "failed"


@dataclass(frozen=True)
class ConversationSummary:
    conversation: Conversation
    message_count: int


@dataclass
class Turn:
    conversation_id: str
    knowledge_base_id: str
    user_message_id: str
    assistant_message_id: str
    question: str
    rewrite: Rewrite
    prepared: PreparedAnswer


def _title(question: str) -> str:
    text = " ".join(question.split())
    if len(text) <= _TITLE_CHARS:
        return text
    return text[:_TITLE_CHARS].rsplit(" ", 1)[0] + "…"


def history_of(messages: Sequence[Message]) -> list[Exchange]:
    """Completed exchanges in order; failed or pending turns are left out."""
    exchanges: list[Exchange] = []
    for user, assistant in pairwise(messages):
        if user.role != "user" or assistant.role != "assistant":
            continue
        if assistant.status == ANSWERED:
            exchanges.append(Exchange(user.standalone_question or user.content, assistant.content))
        elif assistant.status == REFUSED:
            exchanges.append(Exchange(user.standalone_question or user.content, None))
    return exchanges


class ConversationService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        answers: AnswerService,
        llm: LLMClient,
        settings: ConversationSettings,
        *,
        busy_timeout_s: float,
    ) -> None:
        self._sessions = session_factory
        self._answers = answers
        self._llm = llm
        self._settings = settings
        # A pending answer older than this is from a crashed request, not a running one.
        self._busy_timeout = timedelta(seconds=busy_timeout_s)

    @property
    def answers(self) -> AnswerService:
        return self._answers

    # --- CRUD -----------------------------------------------------------------------------------

    def create(self, knowledge_base_id: str, title: str | None = None) -> ConversationSummary:
        with self._sessions() as session:
            if session.get(KnowledgeBase, knowledge_base_id) is None:
                raise NotFoundError(f"Knowledge base {knowledge_base_id} not found")
            conversation = Conversation(
                knowledge_base_id=knowledge_base_id, title=title or DEFAULT_TITLE
            )
            session.add(conversation)
            session.commit()
            session.refresh(conversation)
            return ConversationSummary(conversation, 0)

    def list_conversations(
        self, knowledge_base_id: str, *, limit: int, offset: int
    ) -> tuple[list[ConversationSummary], int]:
        with self._sessions() as session:
            if session.get(KnowledgeBase, knowledge_base_id) is None:
                raise NotFoundError(f"Knowledge base {knowledge_base_id} not found")
            counts = (
                select(Message.conversation_id, func.count().label("n"))
                .group_by(Message.conversation_id)
                .subquery()
            )
            where = Conversation.knowledge_base_id == knowledge_base_id
            total = session.scalar(select(func.count()).select_from(Conversation).where(where))
            rows = session.execute(
                select(Conversation, func.coalesce(counts.c.n, 0))
                .outerjoin(counts, counts.c.conversation_id == Conversation.id)
                .where(where)
                .order_by(Conversation.updated_at.desc(), Conversation.id)
                .limit(limit)
                .offset(offset)
            ).all()
            return [ConversationSummary(c, int(n)) for c, n in rows], int(total or 0)

    def get(self, conversation_id: str) -> Conversation:
        with self._sessions() as session:
            conversation = session.scalar(
                select(Conversation)
                .where(Conversation.id == conversation_id)
                .options(selectinload(Conversation.messages))
            )
            if conversation is None:
                raise NotFoundError(f"Conversation {conversation_id} not found")
            return conversation

    def rename(self, conversation_id: str, title: str) -> ConversationSummary:
        with self._sessions() as session:
            conversation = self._load(session, conversation_id)
            conversation.title = title
            session.commit()
            session.refresh(conversation)
            count = session.scalar(
                select(func.count()).where(Message.conversation_id == conversation_id)
            )
            return ConversationSummary(conversation, int(count or 0))

    def delete(self, conversation_id: str) -> None:
        with self._sessions() as session:
            session.delete(self._load(session, conversation_id))
            session.commit()
        logger.info("conversation.deleted", conversation_id=conversation_id)

    def recover_pending(self) -> int:
        """Mark answers interrupted by a shutdown as failed."""
        with self._sessions() as session:
            result = session.execute(
                update(Message)
                .where(Message.status == PENDING)
                .values(status=FAILED, answer={"error": {"code": "interrupted"}})
            )
            session.commit()
        count = int(result.rowcount or 0)  # type: ignore[attr-defined]
        if count:
            logger.info("conversation.recovered_pending", count=count)
        return count

    # --- turns ----------------------------------------------------------------------------------

    def start_turn(
        self,
        conversation_id: str,
        question: str,
        *,
        rewrite: RewriteMode | None = None,
        top_k: int | None = None,
        mode: RetrievalMode | None = None,
        rerank: bool | None = None,
        document_ids: list[str] | None = None,
        config: GenerationSettings | None = None,
    ) -> Turn:
        with self._sessions() as session:
            conversation = session.scalar(
                select(Conversation)
                .where(Conversation.id == conversation_id)
                .options(selectinload(Conversation.messages))
            )
            if conversation is None:
                raise NotFoundError(f"Conversation {conversation_id} not found")
            self._check_idle(conversation.messages)
            knowledge_base_id = conversation.knowledge_base_id
            history = history_of(conversation.messages)

        # LLM and retrieval work happens outside any database transaction.
        tracer = self._answers.tracer
        trace = tracer.start(
            "conversation_turn", knowledge_base_id=knowledge_base_id, subject_id=conversation_id
        )
        try:
            rewritten = rewrite_question(self._llm, question, history, self._settings, rewrite)
        except BaseException as exc:
            trace.set(question=tracer.question(question), history_turns=len(history))
            trace.finish("failed", error=exc)
            raise
        trace.stage("rewrite", rewritten.duration_ms)
        trace.set(
            history_turns=len(history),
            rewrite={
                "rewritten": rewritten.rewritten,
                "reason": rewritten.reason,
                "standalone": tracer.question(rewritten.standalone)
                if rewritten.standalone != question
                else None,
                "prompt_tokens": rewritten.prompt_tokens,
            },
        )
        prepared = self._answers.prepare(
            knowledge_base_id,
            rewritten.standalone,
            top_k=top_k,
            mode=mode,
            rerank=rerank,
            document_ids=document_ids,
            config=config,
            trace=trace,
        )
        prepared.timings_ms["rewrite"] = rewritten.duration_ms
        try:
            return self._store_turn(
                conversation_id, knowledge_base_id, question, rewritten, prepared
            )
        except BaseException as exc:
            trace.finish("failed", error=exc)
            raise

    def _store_turn(
        self,
        conversation_id: str,
        knowledge_base_id: str,
        question: str,
        rewritten: Rewrite,
        prepared: PreparedAnswer,
    ) -> Turn:

        with self._sessions() as session:
            conversation = self._load(session, conversation_id)
            self._check_idle(
                session.scalars(
                    select(Message).where(Message.conversation_id == conversation_id)
                ).all()
            )
            position = session.scalar(
                select(func.coalesce(func.max(Message.position), -1)).where(
                    Message.conversation_id == conversation_id
                )
            )
            user = Message(
                conversation_id=conversation_id,
                position=int(position if position is not None else -1) + 1,
                role="user",
                content=question,
                standalone_question=rewritten.standalone
                if rewritten.standalone != question
                else None,
            )
            assistant = Message(
                conversation_id=conversation_id,
                position=user.position + 1,
                role="assistant",
                content="",
                status=PENDING,
            )
            session.add_all([user, assistant])
            if conversation.title == DEFAULT_TITLE:
                conversation.title = _title(question)
            conversation.updated_at = utcnow()
            try:
                session.commit()
            except IntegrityError as exc:  # a concurrent turn took the same positions
                raise ConflictError("This conversation is already answering a question") from exc
            return Turn(
                conversation_id=conversation_id,
                knowledge_base_id=knowledge_base_id,
                user_message_id=user.id,
                assistant_message_id=assistant.id,
                question=question,
                rewrite=rewritten,
                prepared=prepared,
            )

    def complete_turn(
        self, turn: Turn, *, status: str, answer: str, payload: dict[str, Any]
    ) -> None:
        self._store(turn, status=status, content=answer, payload=payload)

    def fail_turn(self, turn: Turn, error: dict[str, Any]) -> None:
        self._store(turn, status=FAILED, content="", payload={"error": error})

    def _store(self, turn: Turn, *, status: str, content: str, payload: dict[str, Any]) -> None:
        with self._sessions() as session:
            message = session.get(Message, turn.assistant_message_id)
            if message is None:  # the conversation was deleted while answering
                return
            message.status, message.content, message.answer = status, content, payload
            conversation = session.get(Conversation, turn.conversation_id)
            if conversation is not None:
                conversation.updated_at = utcnow()
            session.commit()

    def _check_idle(self, messages: Sequence[Message]) -> None:
        cutoff = utcnow() - self._busy_timeout
        if any(m.status == PENDING and m.created_at > cutoff for m in messages):
            raise ConflictError("This conversation is already answering a question")

    @staticmethod
    def _load(session: Session, conversation_id: str) -> Conversation:
        conversation = session.get(Conversation, conversation_id)
        if conversation is None:
            raise NotFoundError(f"Conversation {conversation_id} not found")
        return conversation
