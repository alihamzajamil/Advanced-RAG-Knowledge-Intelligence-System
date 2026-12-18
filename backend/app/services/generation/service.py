"""Grounded question answering: retrieve → evidence gate → budgeted context → LLM → checks.

    question → hybrid retrieval + rerank
             → evidence gate: no hits, or best rerank score < threshold → "not found" (no LLM)
             → evidence: deduplicated top hits within the token budget, numbered [1]..[n]
             → llama-server (streamed) → citations resolved → grounding checks

Work is split in two so the API can report errors with proper status codes: ``prepare`` does
everything up to the LLM call (and fails fast); ``generate`` streams the answer.
"""

from __future__ import annotations

import time
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
from typing import Literal

from app.core.config import GenerationSettings, RetrievalMode
from app.core.logging import get_logger
from app.services.generation.context import Evidence, Source, select_evidence
from app.services.generation.grounding import (
    GroundingReport,
    check_grounding,
    resolve_citations,
)
from app.services.generation.prompt import NOT_FOUND, VERIFY_PROMPT, build_messages
from app.services.llm.client import (
    ChatMessage,
    Completion,
    LLMClient,
    LLMUnavailableError,
    TokenDelta,
)
from app.services.observability.tracing import NULL_TRACER, TraceBuilder, Tracer
from app.services.retrieval.service import RetrievalResult, RetrievalService

logger = get_logger(__name__)

AnswerStatus = Literal["answered", "refused"]
RefusalReason = Literal["no_results", "insufficient_evidence", "model_declined"]

# One user-facing sentence for every refusal; ``refusal_reason`` says which check produced it.
NO_ANSWER = (
    "I could not find sufficient information in your uploaded documents to answer this question."
)
REFUSALS: dict[RefusalReason, str] = {
    "no_results": NO_ANSWER,
    "insufficient_evidence": NO_ANSWER,
    "model_declined": NO_ANSWER,
}


VerificationVerdict = Literal["supported", "unsupported", "unclear"]


@dataclass
class Verification:
    """Result of the optional second pass in which the model checks its own answer."""

    verdict: VerificationVerdict
    unsupported_claims: list[str]
    prompt_tokens: int | None
    cached_tokens: int | None
    duration_ms: float


def parse_verification(text: str) -> tuple[VerificationVerdict, list[str]]:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    head = lines[0].upper() if lines else ""
    claims = [line[2:].strip() for line in lines[1:] if line.startswith(("- ", "* "))]
    if head.startswith("UNSUPPORTED"):
        return "unsupported", claims
    if head.startswith("SUPPORTED"):
        return "supported", []
    return "unclear", []


@dataclass
class PreparedAnswer:
    question: str
    config: GenerationSettings
    retrieval: RetrievalResult
    evidence: Evidence
    refusal: RefusalReason | None
    timings_ms: dict[str, float]
    started: float
    trace: TraceBuilder
    warnings: list[str] = field(default_factory=list)

    @property
    def top_rerank_score(self) -> float | None:
        scores = [h.rerank_score for h in self.retrieval.hits if h.rerank_score is not None]
        return max(scores) if scores else None


@dataclass
class AnswerResult:
    prepared: PreparedAnswer
    answer: str
    status: AnswerStatus
    refusal_reason: RefusalReason | None
    citations: list[int]
    grounding: GroundingReport | None
    completion: Completion | None
    llm_model: str | None
    timings_ms: dict[str, float]
    warnings: list[str]
    verification: Verification | None = None

    @property
    def sources(self) -> list[Source]:
        return self.prepared.evidence.sources


@dataclass(frozen=True)
class SourcesEvent:
    prepared: PreparedAnswer


@dataclass(frozen=True)
class TokenEvent:
    text: str


@dataclass(frozen=True)
class DoneEvent:
    result: AnswerResult


AnswerEvent = SourcesEvent | TokenEvent | DoneEvent


MIN_TOKENS_FOR_RATE = 32


def _token_stats(completion: Completion) -> dict[str, float | int | None]:
    """Token counts and llama-server throughput for one completion."""
    prompt, cached = completion.prompt_tokens, completion.cached_tokens or 0
    processed = prompt - cached if prompt is not None else None
    return {
        "prompt": prompt,
        "cached": completion.cached_tokens,
        "completion": completion.completion_tokens,
        # Only meaningful when enough of the prompt was processed rather than read from cache.
        "prompt_per_s": round(processed / (completion.prompt_ms / 1000), 2)
        if processed is not None and processed >= MIN_TOKENS_FOR_RATE and completion.prompt_ms
        else None,
        "decode_per_s": round(completion.completion_tokens / (completion.generation_ms / 1000), 2)
        if completion.completion_tokens and completion.generation_ms
        else None,
    }


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


class _SentinelFilter:
    """Holds back streamed text while it could still be the NOT_FOUND reply, so clients never
    see a partial sentinel; releases it as soon as the answer diverges."""

    def __init__(self) -> None:
        self.text = ""
        self._released = 0

    def push(self, delta: str) -> str:
        self.text += delta
        if self._released == 0 and NOT_FOUND.startswith(self.text.strip()):
            return ""
        out = self.text[self._released :]
        self._released = len(self.text)
        return out


class AnswerService:
    def __init__(
        self,
        retrieval: RetrievalService,
        llm: LLMClient,
        settings: GenerationSettings,
        *,
        tracer: Tracer = NULL_TRACER,
    ) -> None:
        self._retrieval = retrieval
        self._llm = llm
        self._settings = settings
        self._tracer = tracer

    @property
    def tracer(self) -> Tracer:
        return self._tracer

    @property
    def settings(self) -> GenerationSettings:
        return self._settings

    def prepare(
        self,
        knowledge_base_id: str,
        question: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | None = None,
        rerank: bool | None = None,
        document_ids: list[str] | None = None,
        config: GenerationSettings | None = None,
        retrieval_query: str | None = None,
        trace: TraceBuilder | None = None,
    ) -> PreparedAnswer:
        """``config`` overrides the server's generation settings for this request.
        ``retrieval_query`` searches with a different text than the question the model answers
        (a follow-up rewritten into a standalone question). ``trace`` continues a trace the
        caller started (a conversation turn); by default an "answer" trace is started."""
        trace = trace or self._tracer.start("answer", knowledge_base_id=knowledge_base_id)
        try:
            return self._prepare(
                knowledge_base_id,
                question,
                top_k=top_k,
                mode=mode,
                rerank=rerank,
                document_ids=document_ids,
                config=config or self._settings,
                retrieval_query=retrieval_query,
                trace=trace,
            )
        except BaseException as exc:
            trace.set(question=self._tracer.question(question))
            trace.finish("failed", error=exc)
            raise

    def _prepare(
        self,
        knowledge_base_id: str,
        question: str,
        *,
        top_k: int | None,
        mode: RetrievalMode | None,
        rerank: bool | None,
        document_ids: list[str] | None,
        config: GenerationSettings,
        retrieval_query: str | None,
        trace: TraceBuilder,
    ) -> PreparedAnswer:
        started = time.perf_counter()
        retrieval = self._retrieval.retrieve(
            [knowledge_base_id],
            retrieval_query or question,
            top_k=top_k or config.retrieval_top_k,
            mode=mode,
            rerank=rerank,
            document_ids=document_ids,
        )
        timings = {"retrieval": _ms(started)}
        warnings: list[str] = []
        prepared = PreparedAnswer(
            question=question,
            config=config,
            retrieval=retrieval,
            evidence=Evidence(sources=[], tokens=0),
            refusal=None,
            timings_ms=timings,
            started=started,
            trace=trace,
            warnings=warnings,
        )
        if not retrieval.hits:
            prepared.refusal = "no_results"
            return prepared
        if not retrieval.reranked:
            # Only cross-encoder scores are calibrated enough to gate on (cosine and BM25 have no
            # meaningful absolute threshold), so without reranking every non-empty result passes.
            warnings.append("evidence_gate_disabled_without_reranking")
        elif (prepared.top_rerank_score or 0.0) < config.min_rerank_score:
            prepared.refusal = "insufficient_evidence"
            return prepared

        start = time.perf_counter()
        prepared.evidence = select_evidence(
            retrieval.hits,
            self._llm.count_tokens,
            budget_tokens=config.context_tokens,
            max_sources=config.max_sources,
        )
        timings["context"] = _ms(start)
        if prepared.evidence.tokens > config.context_tokens:
            warnings.append("best_source_exceeds_context_budget")
        if any(source.removed_instructions for source in prepared.evidence.sources):
            # Planted instructions were filtered out of the prompt; the stored text is intact.
            warnings.append("instructions_removed_from_sources")
        return prepared

    def generate(self, prepared: PreparedAnswer) -> Generator[AnswerEvent, None, None]:
        """Stream the answer. The trace is recorded when generation ends: answered or refused,
        failed (LLM error), or cancelled (the consumer stopped early, e.g. a disconnect)."""
        result: AnswerResult | None = None
        try:
            for event in self._generate(prepared):
                if isinstance(event, DoneEvent):
                    result = event.result
                yield event
        except GeneratorExit:
            # Closed after the answer was complete (e.g. right after `done` was sent): it was
            # answered, and that is what the conversation stored.
            self._record(prepared, result, result.status if result else "cancelled")
            raise
        except BaseException as exc:
            self._record(prepared, result, "failed", error=exc)
            raise
        else:
            self._record(prepared, result, result.status if result else "failed")

    def _record(
        self,
        prepared: PreparedAnswer,
        result: AnswerResult | None,
        status: str,
        *,
        error: BaseException | None = None,
    ) -> None:
        trace = prepared.trace
        if trace.recorded:
            return
        retrieval = prepared.retrieval
        config = prepared.config
        timings = result.timings_ms if result is not None else prepared.timings_ms
        stage_order = ("rewrite", "retrieval", "context", "time_to_first_token", "generation")
        for name in stage_order:
            trace.stage(name, timings.get(name))
            if name == "retrieval":
                trace.stages_from(retrieval.timings_ms, prefix="retrieval.")
        completion = result.completion if result is not None else None
        if completion is not None:
            trace.stage("generation.prompt", completion.prompt_ms)
            trace.stage("generation.decode", completion.generation_ms)
        trace.stage("verification", timings.get("verification"))
        trace.stage("total", timings.get("total") if result is not None else None)
        trace.set(
            question=self._tracer.question(prepared.question),
            mode=retrieval.mode,
            reranked=retrieval.reranked,
            candidates=retrieval.candidates,
            retrieved_chunks=len(retrieval.hits),
            top_rerank_score=prepared.top_rerank_score,
            sources=len(prepared.evidence.sources),
            context_tokens=prepared.evidence.tokens,
            models={
                "llm": result.llm_model if result is not None else None,
                "embedding": retrieval.embedding_model,
                "reranker": retrieval.reranker_model,
            },
            config={
                "context_tokens": config.context_tokens,
                "max_sources": config.max_sources,
                "max_answer_tokens": config.max_answer_tokens,
                "temperature": config.temperature,
                "min_rerank_score": config.min_rerank_score,
                "verify": config.verify,
            },
        )
        if result is not None:
            trace.set(
                refusal_reason=result.refusal_reason,
                citations=len(result.citations),
                grounding=result.grounding.status if result.grounding else None,
                verification=result.verification.verdict if result.verification else None,
                warnings=result.warnings or None,
            )
        if completion is not None:
            trace.set(tokens=_token_stats(completion))
        trace.finish(status, error=error)

    def _generate(self, prepared: PreparedAnswer) -> Iterator[AnswerEvent]:
        yield SourcesEvent(prepared)
        if prepared.refusal is not None:
            yield DoneEvent(self._finish(prepared, REFUSALS[prepared.refusal], None, None))
            return

        config = prepared.config
        messages = build_messages(prepared.question, prepared.evidence.sources)
        sentinel = _SentinelFilter()
        completion: Completion | None = None
        start = time.perf_counter()
        first_token: float | None = None
        for event in self._llm.stream_chat(
            messages, max_tokens=config.max_answer_tokens, temperature=config.temperature
        ):
            if isinstance(event, TokenDelta):
                if first_token is None:
                    first_token = _ms(start)
                released = sentinel.push(event.text)
                if released:
                    yield TokenEvent(released)
            elif isinstance(event, Completion):
                completion = event
        prepared.timings_ms["time_to_first_token"] = first_token if first_token is not None else 0
        prepared.timings_ms["generation"] = _ms(start)
        result = self._finish(prepared, sentinel.text.strip(), completion, start)
        if config.verify and result.status == "answered":
            result.verification = self._verify(messages, sentinel.text, config, result.warnings)
            if result.verification is not None:
                result.timings_ms["verification"] = result.verification.duration_ms
            result.timings_ms["total"] = _ms(prepared.started)
        yield DoneEvent(result)

    def _verify(
        self,
        messages: list[ChatMessage],
        answer: str,
        config: GenerationSettings,
        warnings: list[str],
    ) -> Verification | None:
        """Ask the model to check its answer. The conversation so far is the same prompt the
        server just processed, so its KV cache covers everything except the answer and the
        instruction."""
        start = time.perf_counter()
        follow_up = [
            *messages,
            ChatMessage("assistant", answer),
            ChatMessage("user", VERIFY_PROMPT),
        ]
        text, completion = "", None
        try:
            for event in self._llm.stream_chat(
                follow_up, max_tokens=config.verify_max_tokens, temperature=0.0
            ):
                if isinstance(event, TokenDelta):
                    text += event.text
                else:
                    completion = event
        except LLMUnavailableError as exc:
            logger.warning("answer.verification_failed", error=exc.message)
            warnings.append("verification_failed")
            return None
        verdict, claims = parse_verification(text)
        return Verification(
            verdict=verdict,
            unsupported_claims=claims,
            prompt_tokens=completion.prompt_tokens if completion else None,
            cached_tokens=completion.cached_tokens if completion else None,
            duration_ms=_ms(start),
        )

    def answer(self, prepared: PreparedAnswer) -> AnswerResult:
        """Non-streaming: run ``generate`` to completion."""
        result: AnswerResult | None = None
        for event in self.generate(prepared):
            if isinstance(event, DoneEvent):
                result = event.result
        if result is None:  # pragma: no cover - generate always ends with DoneEvent
            raise RuntimeError("answer generation ended without a result")
        return result

    def _finish(
        self,
        prepared: PreparedAnswer,
        text: str,
        completion: Completion | None,
        generation_start: float | None,
    ) -> AnswerResult:
        warnings = list(prepared.warnings)
        status: AnswerStatus = "answered"
        reason = prepared.refusal
        grounding: GroundingReport | None = None
        citations: list[int] = []
        if reason is not None:
            status = "refused"
        elif text == NOT_FOUND or not text:
            status, reason, text = "refused", "model_declined", REFUSALS["model_declined"]
        else:
            valid, _ = resolve_citations(text, prepared.evidence.sources)
            citations = [c.number for c in valid]
            grounding = check_grounding(text, prepared.evidence.sources)
            if completion is not None and completion.finish_reason == "length":
                warnings.append("answer_truncated")
        prepared.timings_ms["total"] = _ms(prepared.started)
        result = AnswerResult(
            prepared=prepared,
            answer=text,
            status=status,
            refusal_reason=reason,
            citations=citations,
            grounding=grounding,
            completion=completion,
            llm_model=(completion.model if completion and completion.model else None)
            or (self._llm.model_name if generation_start is not None else None),
            timings_ms=dict(prepared.timings_ms),
            warnings=warnings,
        )
        logger.info(
            "answer.completed",
            status=status,
            refusal_reason=reason,
            sources=len(prepared.evidence.sources),
            context_tokens=prepared.evidence.tokens,
            citations=len(citations),
            grounding=grounding.status if grounding else None,
            prompt_tokens=completion.prompt_tokens if completion else None,
            cached_tokens=completion.cached_tokens if completion else None,
            completion_tokens=completion.completion_tokens if completion else None,
            timings_ms=result.timings_ms,
        )
        return result
