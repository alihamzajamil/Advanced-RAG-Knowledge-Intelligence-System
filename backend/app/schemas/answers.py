"""Question-answering API schemas."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.core.config import RetrievalMode

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class AnswerOptions(BaseModel):
    """Retrieval and generation options; unset fields use the server settings."""

    stream: bool = Field(
        default=False,
        description="Stream the answer as Server-Sent Events (events: sources, token, done, "
        "error) instead of returning one JSON response.",
    )
    top_k: int | None = Field(
        default=None, ge=1, le=50, description="Retrieved candidates considered as evidence."
    )
    mode: RetrievalMode | None = None
    rerank: bool | None = Field(
        default=None,
        description="Rerank candidates with the cross-encoder. Its score drives the evidence "
        "check; with reranking off, any non-empty result is passed to the model.",
    )
    document_ids: list[str] | None = Field(default=None, max_length=100)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_answer_tokens: int | None = Field(default=None, ge=16, le=4096)
    context_tokens: int | None = Field(
        default=None, ge=100, le=16000, description="Evidence budget, in LLM tokens."
    )
    max_sources: int | None = Field(default=None, ge=1, le=20)
    verify: bool | None = Field(
        default=None,
        description="After answering, ask the model to check its answer against the sources "
        "(a second, mostly cached LLM pass).",
    )

    def generation_overrides(self) -> dict[str, object]:
        fields = ("temperature", "max_answer_tokens", "context_tokens", "max_sources", "verify")
        return {name: getattr(self, name) for name in fields if getattr(self, name) is not None}


class AskRequest(AnswerOptions):
    question: Question


class SourceRead(BaseModel):
    number: int = Field(description="The [n] the answer cites.")
    cited: bool
    chunk_id: str
    document_id: str
    filename: str
    title: str | None
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int
    text: str
    tokens: int = Field(description="LLM tokens this source used in the prompt.")
    score: float
    rerank_score: float | None


class GroundingRead(BaseModel):
    """Deterministic checks on the answer (heuristics, not proof of faithfulness)."""

    status: Literal["grounded", "partially_grounded", "ungrounded", "not_applicable"]
    cited_sources: list[int]
    invalid_citations: list[int] = Field(description="Cited numbers with no such source.")
    sentences: int
    uncited_sentences: list[str]
    unsupported_numbers: list[str] = Field(
        description="Numbers in the answer found in none of the sources it cites."
    )
    weakly_supported_sentences: list[str]
    lexical_support: float | None = Field(
        description="Mean share of each cited sentence's content words found in its sources."
    )


class RetrievalSummary(BaseModel):
    mode: RetrievalMode
    reranked: bool
    embedding_model: str | None
    reranker_model: str | None
    top_rerank_score: float | None
    candidates: dict[str, int]
    timings_ms: dict[str, float]
    context_tokens: int
    skipped_duplicates: int
    skipped_over_budget: int


class LLMUsage(BaseModel):
    model: str | None
    prompt_tokens: int | None
    cached_prompt_tokens: int | None
    completion_tokens: int | None
    finish_reason: str | None
    prompt_ms: float | None
    generation_ms: float | None


class VerificationRead(BaseModel):
    verdict: Literal["supported", "unsupported", "unclear"]
    unsupported_claims: list[str]
    prompt_tokens: int | None
    cached_prompt_tokens: int | None
    duration_ms: float


class AnswerResponse(BaseModel):
    question: str
    answer: str
    status: Literal["answered", "refused"]
    refusal_reason: Literal["no_results", "insufficient_evidence", "model_declined"] | None
    citations: list[int] = Field(description="Cited source numbers, in order of first use.")
    sources: list[SourceRead]
    grounding: GroundingRead | None
    verification: VerificationRead | None
    retrieval: RetrievalSummary
    llm: LLMUsage | None
    timings_ms: dict[str, float]
    warnings: list[str]
