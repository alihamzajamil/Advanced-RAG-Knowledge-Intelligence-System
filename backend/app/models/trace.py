"""Traces: one row per answer, search, conversation turn or processed document."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Float, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.database.types import UTCDateTime, new_id, utcnow


class Trace(Base):
    __tablename__ = "traces"
    __table_args__ = (Index("ix_traces_kind_created_at", "kind", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # "answer" | "conversation_turn" | "search" | "document"
    kind: Mapped[str] = mapped_column(String(32))
    # answers: "answered" | "refused" | "failed" | "cancelled"; others: "ok" | "failed";
    # documents also "discarded" (deleted or re-queued while processing)
    status: Mapped[str] = mapped_column(String(16))
    request_id: Mapped[str | None] = mapped_column(String(64), default=None, index=True)
    # Not foreign keys: traces outlive the knowledge bases and documents they describe.
    knowledge_base_id: Mapped[str | None] = mapped_column(String(32), default=None)
    subject_id: Mapped[str | None] = mapped_column(String(32), default=None)
    total_ms: Mapped[float] = mapped_column(Float)
    # Stage durations in milliseconds, in pipeline order; "a.b" is a sub-stage of "a".
    stages: Mapped[dict[str, float]] = mapped_column(JSON)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String(500), default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
