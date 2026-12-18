"""Experiment configuration: which variants to compare.

A retrieval plan is a matrix (every combination is evaluated); an answer plan lists variants
explicitly, because each answer variant costs minutes of LLM time.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.core.config import ChunkingConfig, RetrievalMode


class IndexSetup(BaseModel):
    """How the corpus is indexed: one knowledge base per distinct setup."""

    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    embedding_model: str | None = Field(default=None, description="Default: server setting.")
    contextual_headers: bool | None = None

    def key(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True)

    def label(self) -> str:
        c = self.chunking
        parts = [f"{c.strategy}/{c.chunk_size}"]
        if c.chunk_overlap:
            parts[0] += f"+{c.chunk_overlap}"
        if self.embedding_model:
            parts.append(self.embedding_model.rsplit("/", 1)[-1])
        if self.contextual_headers is False:
            parts.append("no-headers")
        return " ".join(parts)


class RetrievalVariant(BaseModel):
    index: IndexSetup
    mode: RetrievalMode
    rerank: bool

    def label(self) -> str:
        return f"{self.index.label()}, {self.mode}{' + rerank' if self.rerank else ''}"


class RetrievalMatrix(BaseModel):
    chunking: list[ChunkingConfig] = Field(default_factory=lambda: [ChunkingConfig()])
    # Pydantic copies mutable defaults per instance.
    embedding_model: list[str | None] = [None]
    contextual_headers: list[bool | None] = [None]
    mode: list[RetrievalMode] = ["hybrid"]
    rerank: list[bool] = [True]


class RetrievalPlan(BaseModel):
    k: list[int] = Field(default_factory=lambda: [1, 3, 5, 10])
    matrix: RetrievalMatrix = Field(default_factory=RetrievalMatrix)

    def variants(self) -> list[RetrievalVariant]:
        m = self.matrix
        return [
            RetrievalVariant(
                index=IndexSetup(chunking=c, embedding_model=e, contextual_headers=h),
                mode=mode,
                rerank=rerank,
            )
            for c, e, h, mode, rerank in itertools.product(
                m.chunking, m.embedding_model, m.contextual_headers, m.mode, m.rerank
            )
        ]


class AnswerVariant(BaseModel):
    name: str
    index: IndexSetup = Field(default_factory=IndexSetup)
    mode: RetrievalMode | None = None
    rerank: bool | None = None
    generation: dict[str, Any] = Field(
        default_factory=dict, description="Overrides of the generation settings."
    )


class AnswerPlan(BaseModel):
    variants: list[AnswerVariant]
    questions: list[str] | None = Field(default=None, description="Subset of question ids.")


class ExperimentConfig(BaseModel):
    name: str
    description: str = ""
    dataset: str = Field(description="Dataset file, relative to the repository root.")
    retrieval: RetrievalPlan | None = None
    answers: AnswerPlan | None = None


def load_experiment(path: Path) -> ExperimentConfig:
    return ExperimentConfig.model_validate(json.loads(path.read_text()))
