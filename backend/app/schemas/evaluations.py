"""Evaluation API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.services.evaluation.config import ExperimentConfig


class DatasetRead(BaseModel):
    file: str
    name: str
    description: str
    questions: int
    answerable: int
    documents: list[str]


class PresetRead(BaseModel):
    file: str
    config: ExperimentConfig


class EvaluationCreate(BaseModel):
    """Start a run from a preset (file name in evaluation/configs) or an inline configuration."""

    preset: str | None = Field(default=None, examples=["retrieval.json"])
    config: ExperimentConfig | None = None

    @model_validator(mode="after")
    def _one_source(self) -> EvaluationCreate:
        if (self.preset is None) == (self.config is None):
            raise ValueError("give exactly one of 'preset' or 'config'")
        return self


class EvaluationSummary(BaseModel):
    id: str
    name: str
    status: str
    progress: dict[str, Any] | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class EvaluationDetail(EvaluationSummary):
    config: dict[str, Any]
    result: dict[str, Any] | None


class EvaluationList(BaseModel):
    items: list[EvaluationSummary]
