"""Question answering over a knowledge base, as JSON or streamed Server-Sent Events."""

from __future__ import annotations

import json
from collections.abc import Generator
from dataclasses import asdict

from fastapi import APIRouter, Request

from app.api.dependencies import AnswerServiceDep
from app.api.streaming import EventStreamResponse
from app.core.errors import AppError, error_body
from app.core.logging import get_logger
from app.schemas.answers import (
    AnswerResponse,
    AskRequest,
    GroundingRead,
    LLMUsage,
    RetrievalSummary,
    SourceRead,
    VerificationRead,
)
from app.services.generation.service import (
    AnswerEvent,
    AnswerResult,
    DoneEvent,
    PreparedAnswer,
    SourcesEvent,
    TokenEvent,
)

logger = get_logger(__name__)
router = APIRouter(tags=["answers"])


def source_reads(prepared: PreparedAnswer, cited: set[int]) -> list[SourceRead]:
    return [
        SourceRead(
            number=source.number,
            cited=source.number in cited,
            chunk_id=source.hit.chunk.id,
            document_id=source.hit.document.id,
            filename=source.hit.document.filename,
            title=source.hit.document.title,
            section_path=source.hit.chunk.section_path,
            page_start=source.hit.chunk.page_start,
            page_end=source.hit.chunk.page_end,
            char_start=source.hit.chunk.char_start,
            char_end=source.hit.chunk.char_end,
            text=source.text,
            tokens=source.tokens,
            score=round(source.hit.score, 6),
            rerank_score=None
            if source.hit.rerank_score is None
            else round(source.hit.rerank_score, 6),
        )
        for source in prepared.evidence.sources
    ]


def retrieval_summary(prepared: PreparedAnswer) -> RetrievalSummary:
    result, evidence = prepared.retrieval, prepared.evidence
    top = prepared.top_rerank_score
    return RetrievalSummary(
        mode=result.mode,
        reranked=result.reranked,
        embedding_model=result.embedding_model,
        reranker_model=result.reranker_model,
        top_rerank_score=None if top is None else round(top, 6),
        candidates=result.candidates,
        timings_ms=result.timings_ms,
        context_tokens=evidence.tokens,
        skipped_duplicates=evidence.skipped_duplicates,
        skipped_over_budget=evidence.skipped_over_budget,
    )


def to_response(result: AnswerResult) -> AnswerResponse:
    completion = result.completion
    return AnswerResponse(
        question=result.prepared.question,
        answer=result.answer,
        status=result.status,
        refusal_reason=result.refusal_reason,
        citations=result.citations,
        sources=source_reads(result.prepared, set(result.citations)),
        grounding=GroundingRead(**asdict(result.grounding)) if result.grounding else None,
        verification=None
        if result.verification is None
        else VerificationRead(
            verdict=result.verification.verdict,
            unsupported_claims=result.verification.unsupported_claims,
            prompt_tokens=result.verification.prompt_tokens,
            cached_prompt_tokens=result.verification.cached_tokens,
            duration_ms=result.verification.duration_ms,
        ),
        retrieval=retrieval_summary(result.prepared),
        llm=None
        if completion is None
        else LLMUsage(
            model=result.llm_model,
            prompt_tokens=completion.prompt_tokens,
            cached_prompt_tokens=completion.cached_tokens,
            completion_tokens=completion.completion_tokens,
            finish_reason=completion.finish_reason,
            prompt_ms=completion.prompt_ms,
            generation_ms=completion.generation_ms,
        ),
        timings_ms=result.timings_ms,
        warnings=result.warnings,
    )


def sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _event_stream(
    events: Generator[AnswerEvent, None, None], request_id: str | None
) -> Generator[str, None, None]:
    try:
        for event in events:
            if isinstance(event, SourcesEvent):
                payload = {
                    "sources": [s.model_dump() for s in source_reads(event.prepared, set())],
                    "retrieval": retrieval_summary(event.prepared).model_dump(),
                }
                yield sse("sources", payload)
            elif isinstance(event, TokenEvent):
                yield sse("token", {"text": event.text})
            elif isinstance(event, DoneEvent):
                yield sse("done", to_response(event.result).model_dump(mode="json"))
    except AppError as exc:
        # Headers are already sent: report the failure in-band.
        logger.warning("answer.stream_failed", code=exc.code, error=exc.message)
        yield sse("error", error_body(exc.code, exc.message, request_id, exc.details))
    except Exception:
        logger.exception("answer.stream_failed")
        yield sse("error", error_body("internal_error", "Answer generation failed", request_id))
    finally:
        events.close()  # stops generation and records the trace now, not at garbage collection


@router.post(
    "/knowledge-bases/{knowledge_base_id}/ask",
    response_model=AnswerResponse,
    summary="Answer a question from the knowledge base, with citations",
    description=(
        "Retrieves evidence (hybrid search + reranking), refuses without calling the LLM when "
        "the evidence is too weak, otherwise asks the local LLM to answer using only numbered "
        "sources and checks the citations. With `stream: true` the response is "
        "`text/event-stream`: `sources` (evidence), then `token` deltas, then `done` (this "
        "schema), or `error`."
    ),
    responses={200: {"content": {"text/event-stream": {}}}},
)
def ask(
    knowledge_base_id: str, body: AskRequest, service: AnswerServiceDep, request: Request
) -> AnswerResponse | EventStreamResponse:
    prepared = service.prepare(
        knowledge_base_id,
        body.question,
        top_k=body.top_k,
        mode=body.mode,
        rerank=body.rerank,
        document_ids=body.document_ids,
        config=service.settings.model_copy(update=body.generation_overrides()),
    )
    if body.stream:
        return EventStreamResponse(
            _event_stream(service.generate(prepared), getattr(request.state, "request_id", None))
        )
    return to_response(service.answer(prepared))
