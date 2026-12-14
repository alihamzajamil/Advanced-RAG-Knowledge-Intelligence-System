"""Health and readiness response schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Liveness: the process is up and serving requests."""

    status: Literal["ok"]
    app: str
    version: str
    environment: str


class DependencyStatus(BaseModel):
    """Result of checking one dependency."""

    status: Literal["ok", "unavailable"]
    latency_ms: float
    detail: str | None = None


class ReadinessResponse(BaseModel):
    """Readiness: whether dependencies are usable.

    ``degraded`` means the API works (documents can be managed and indexed) but answer
    generation is unavailable because the LLM server is not reachable.
    """

    status: Literal["ready", "degraded", "unavailable"]
    checks: dict[str, DependencyStatus]
