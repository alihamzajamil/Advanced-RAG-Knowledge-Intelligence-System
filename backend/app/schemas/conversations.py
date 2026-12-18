"""Conversation API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints

from app.core.config import RewriteMode
from app.schemas.answers import AnswerOptions, AnswerResponse, Question

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ConversationCreate(BaseModel):
    title: Title | None = Field(default=None, description="Default: the first question, shortened.")


class ConversationUpdate(BaseModel):
    title: Title


class ConversationRead(BaseModel):
    id: str
    knowledge_base_id: str
    title: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ConversationList(BaseModel):
    items: list[ConversationRead]
    total: int
    limit: int
    offset: int


class MessageRead(BaseModel):
    id: str
    position: int
    role: str
    content: str
    status: str | None = Field(
        description="Assistant messages: answered, refused, failed, pending."
    )
    standalone_question: str | None = Field(
        description="User messages: the rewritten question used for retrieval, if any."
    )
    answer: dict[str, Any] | None = Field(
        description="Assistant messages: the full answer as returned when it was given "
        "(sources with text and scores, grounding, timings), or the error."
    )
    created_at: datetime


class ConversationDetail(ConversationRead):
    messages: list[MessageRead]


class MessageCreate(AnswerOptions):
    question: Question
    rewrite: RewriteMode | None = Field(
        default=None,
        description="Follow-up handling: auto (rewrite questions that look like follow-ups), "
        "always or never. Default: server setting.",
    )


class RewriteRead(BaseModel):
    original_question: str
    standalone_question: str
    rewritten: bool = Field(description="Whether the LLM was asked to rewrite the question.")
    reason: str
    duration_ms: float


class TurnResponse(AnswerResponse):
    conversation_id: str
    user_message_id: str
    assistant_message_id: str
    rewrite: RewriteRead
