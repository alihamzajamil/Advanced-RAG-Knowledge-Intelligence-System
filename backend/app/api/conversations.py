"""Conversations: persisted, knowledge-base-scoped question threads with follow-up questions."""

from __future__ import annotations

from collections.abc import Generator
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status

from app.api.answers import retrieval_summary, source_reads, sse, to_response
from app.api.dependencies import ConversationServiceDep
from app.api.streaming import EventStreamResponse
from app.core.errors import AppError, error_body
from app.core.logging import get_logger
from app.models.conversation import Conversation
from app.schemas.conversations import (
    ConversationCreate,
    ConversationDetail,
    ConversationList,
    ConversationRead,
    ConversationUpdate,
    MessageCreate,
    MessageRead,
    RewriteRead,
    TurnResponse,
)
from app.services.conversations.service import ConversationService, ConversationSummary, Turn
from app.services.generation.service import AnswerResult, DoneEvent, SourcesEvent, TokenEvent

logger = get_logger(__name__)
router = APIRouter(tags=["conversations"])


def _read(summary: ConversationSummary) -> ConversationRead:
    c = summary.conversation
    return ConversationRead(
        id=c.id,
        knowledge_base_id=c.knowledge_base_id,
        title=c.title,
        message_count=summary.message_count,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


def _detail(conversation: Conversation) -> ConversationDetail:
    return ConversationDetail(
        **_read(ConversationSummary(conversation, len(conversation.messages))).model_dump(),
        messages=[
            MessageRead(
                id=m.id,
                position=m.position,
                role=m.role,
                content=m.content,
                status=m.status,
                standalone_question=m.standalone_question,
                answer=m.answer,
                created_at=m.created_at,
            )
            for m in conversation.messages
        ],
    )


def _turn_response(turn: Turn, result: AnswerResult) -> TurnResponse:
    answer = to_response(result)
    timings = dict(answer.timings_ms)
    timings["total"] = round(timings.get("total", 0.0) + turn.rewrite.duration_ms, 2)
    return TurnResponse(
        **answer.model_dump(exclude={"question", "timings_ms"}),
        question=turn.question,
        timings_ms=timings,
        conversation_id=turn.conversation_id,
        user_message_id=turn.user_message_id,
        assistant_message_id=turn.assistant_message_id,
        rewrite=_rewrite(turn),
    )


def _rewrite(turn: Turn) -> RewriteRead:
    r = turn.rewrite
    return RewriteRead(
        original_question=r.original,
        standalone_question=r.standalone,
        rewritten=r.rewritten,
        reason=r.reason,
        duration_ms=r.duration_ms,
    )


def _complete(service: ConversationService, turn: Turn, result: AnswerResult) -> TurnResponse:
    response = _turn_response(turn, result)
    service.complete_turn(
        turn,
        status=response.status,
        answer=response.answer,
        payload=response.model_dump(mode="json"),
    )
    return response


def _error(exc: Exception, request_id: str | None) -> dict[str, Any]:
    if isinstance(exc, AppError):
        return error_body(exc.code, exc.message, request_id, exc.details)
    return error_body("internal_error", "Answer generation failed", request_id)


def _turn_stream(
    service: ConversationService, turn: Turn, request_id: str | None
) -> Generator[str, None, None]:
    finished = False
    events = service.answers.generate(turn.prepared)
    try:
        yield sse(
            "turn",
            {
                "conversation_id": turn.conversation_id,
                "user_message_id": turn.user_message_id,
                "assistant_message_id": turn.assistant_message_id,
                "rewrite": _rewrite(turn).model_dump(),
            },
        )
        for event in events:
            if isinstance(event, SourcesEvent):
                yield sse(
                    "sources",
                    {
                        "sources": [s.model_dump() for s in source_reads(event.prepared, set())],
                        "retrieval": retrieval_summary(event.prepared).model_dump(),
                    },
                )
            elif isinstance(event, TokenEvent):
                yield sse("token", {"text": event.text})
            elif isinstance(event, DoneEvent):
                response = _complete(service, turn, event.result)
                finished = True
                yield sse("done", response.model_dump(mode="json"))
    except Exception as exc:
        body = _error(exc, request_id)
        logger.warning("conversation.turn_failed", code=body["error"]["code"], exc_info=True)
        service.fail_turn(turn, body["error"])
        finished = True
        yield sse("error", body)
    finally:
        events.close()  # stops generation and records the trace now, not at garbage collection
        if not finished:  # the client went away mid-answer
            service.fail_turn(turn, {"code": "cancelled", "message": "The client disconnected"})


@router.post(
    "/knowledge-bases/{knowledge_base_id}/conversations",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    knowledge_base_id: str, body: ConversationCreate, service: ConversationServiceDep
) -> ConversationRead:
    return _read(service.create(knowledge_base_id, body.title))


@router.get("/knowledge-bases/{knowledge_base_id}/conversations", response_model=ConversationList)
def list_conversations(
    knowledge_base_id: str,
    service: ConversationServiceDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ConversationList:
    items, total = service.list_conversations(knowledge_base_id, limit=limit, offset=offset)
    return ConversationList(
        items=[_read(item) for item in items], total=total, limit=limit, offset=offset
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: str, service: ConversationServiceDep) -> ConversationDetail:
    return _detail(service.get(conversation_id))


@router.patch("/conversations/{conversation_id}", response_model=ConversationRead)
def rename_conversation(
    conversation_id: str, body: ConversationUpdate, service: ConversationServiceDep
) -> ConversationRead:
    return _read(service.rename(conversation_id, body.title))


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: str, service: ConversationServiceDep) -> Response:
    service.delete(conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=TurnResponse,
    summary="Ask a question in a conversation",
    description=(
        "Follow-up questions that depend on earlier turns are rewritten into standalone "
        "questions by the local LLM (only when needed in `auto` mode), then answered like "
        "`/ask`. The question and the answer snapshot are stored. With `stream: true` the "
        "events are `turn`, `sources`, `token`..., then `done` (this schema) or `error`. "
        "409 if the conversation is still answering a previous question."
    ),
    responses={200: {"content": {"text/event-stream": {}}}},
)
def ask_in_conversation(
    conversation_id: str,
    body: MessageCreate,
    service: ConversationServiceDep,
    request: Request,
) -> TurnResponse | EventStreamResponse:
    turn = service.start_turn(
        conversation_id,
        body.question,
        rewrite=body.rewrite,
        top_k=body.top_k,
        mode=body.mode,
        rerank=body.rerank,
        document_ids=body.document_ids,
        config=service.answers.settings.model_copy(update=body.generation_overrides()),
    )
    request_id = getattr(request.state, "request_id", None)
    if body.stream:
        return EventStreamResponse(_turn_stream(service, turn, request_id))
    try:
        result = service.answers.answer(turn.prepared)
    except Exception as exc:
        service.fail_turn(turn, _error(exc, request_id)["error"])
        raise
    return _complete(service, turn, result)
