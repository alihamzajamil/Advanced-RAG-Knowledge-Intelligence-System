"""Evaluation datasets: questions with expected answers and labelled evidence.

Evidence is labelled as verbatim quotes, not chunk ids: chunk ids change with every chunking
configuration, while a quote can be located in any of them. A retrieved chunk "supports" a
question when it covers the quote (see ``matching``). Page labels are checked against where the
quote actually is, so a mislabelled dataset fails loudly instead of skewing the metrics.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field, model_validator


class EvidenceSpec(BaseModel):
    document: str = Field(description="File name in the corpus.")
    pages: list[int] | None = Field(
        default=None, description="Physical pages (paginated formats only)."
    )
    text: str = Field(min_length=3, description="Verbatim quote (whitespace-insensitive).")


class EvalQuestion(BaseModel):
    id: str
    question: str = Field(min_length=1)
    expected_answer: str = ""
    answerable: bool
    evidence: list[EvidenceSpec] = Field(default_factory=list)
    key_facts: list[str] = Field(
        default_factory=list,
        description="Facts a correct answer must state; 'a|b' accepts either spelling.",
    )
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> EvalQuestion:
        if self.answerable and not self.evidence:
            raise ValueError(f"{self.id}: an answerable question needs evidence")
        if not self.answerable and (self.evidence or self.key_facts):
            raise ValueError(f"{self.id}: an unanswerable question has no evidence or facts")
        return self


class EvalDataset(BaseModel):
    name: str
    description: str = ""
    corpus: str = Field(description="Corpus directory, relative to the repository root.")
    questions: list[EvalQuestion]

    @model_validator(mode="after")
    def _unique_ids(self) -> EvalDataset:
        ids = [q.id for q in self.questions]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate question ids: {duplicates}")
        return self

    def corpus_dir(self, repo_root: Path) -> Path:
        return (repo_root / self.corpus).resolve()

    def documents(self) -> set[str]:
        return {e.document for q in self.questions for e in q.evidence}


def load_dataset(path: Path) -> EvalDataset:
    return EvalDataset.model_validate(json.loads(path.read_text()))
