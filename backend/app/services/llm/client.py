"""Client for llama.cpp's ``llama-server`` (OpenAI-compatible chat API, streamed over SSE).

Only llama-server features that exist in the pinned build are used (verified against build
12977): ``/v1/chat/completions`` with ``stream``, its per-request ``timings`` object, and
``/tokenize`` for exact prompt budgeting with the served model's own tokenizer.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

from app.core.errors import ServiceUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)


class LLMUnavailableError(ServiceUnavailableError):
    code = "llm_unavailable"


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class TokenDelta:
    text: str


@dataclass(frozen=True)
class Completion:
    """End of a streamed completion, with llama-server's own measurements when provided."""

    finish_reason: str | None
    prompt_tokens: int | None = None
    cached_tokens: int | None = None
    completion_tokens: int | None = None
    prompt_ms: float | None = None
    generation_ms: float | None = None
    model: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


StreamEvent = TokenDelta | Completion


class LLMClient(Protocol):
    @property
    def model_name(self) -> str: ...

    def count_tokens(self, text: str) -> int: ...

    def stream_chat(
        self, messages: Sequence[ChatMessage], *, max_tokens: int, temperature: float
    ) -> Iterator[StreamEvent]: ...


class LlamaServerClient:
    """Synchronous client: requests run in FastAPI's worker threads, like the rest of the
    retrieval pipeline. One pooled connection set, closed with the app."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float,
        connect_timeout_s: float = 3.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self._base_url,
            timeout=httpx.Timeout(timeout_s, connect=connect_timeout_s),
            transport=transport,
        )
        self._model_name: str | None = None

    @property
    def model_name(self) -> str:
        if self._model_name is None:
            try:
                props = self._request("GET", "/props").json()
            except LLMUnavailableError:
                return "unknown"
            path = str(props.get("model_path") or props.get("model_alias") or "unknown")
            self._model_name = path.rsplit("/", 1)[-1]
        return self._model_name

    def close(self) -> None:
        self._client.close()

    def server_info(self, timeout_s: float = 2.0) -> dict[str, Any]:
        """What llama-server reports about itself: model file, context size, slots, build."""
        try:
            response = self._client.get("/props", timeout=timeout_s)
            response.raise_for_status()
            props = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            return {"reachable": False, "detail": type(exc).__name__}
        settings = props.get("default_generation_settings") or {}
        return {
            "reachable": True,
            "model": _basename(props.get("model_path")),
            "context_size": _int(settings.get("n_ctx")),
            "slots": _int(props.get("total_slots")),
            "build": props.get("build_info"),
        }

    def count_tokens(self, text: str) -> int:
        """Exact token count with the served model's tokenizer."""
        tokens = self._request("POST", "/tokenize", json={"content": text}).json()["tokens"]
        return len(tokens)

    def stream_chat(
        self, messages: Sequence[ChatMessage], *, max_tokens: int, temperature: float
    ) -> Iterator[StreamEvent]:
        payload = {
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "cache_prompt": True,  # reuse the KV cache for the shared system-prompt prefix
        }
        start = time.perf_counter()
        try:
            with self._client.stream("POST", "/v1/chat/completions", json=payload) as response:
                if response.status_code != 200:
                    response.read()
                    raise LLMUnavailableError(
                        f"LLM server returned HTTP {response.status_code}",
                        details={"body": response.text[:500]},
                    )
                yield from self._parse_stream(response.iter_lines())
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(
                f"The LLM server at {self._base_url} is not reachable ({type(exc).__name__}). "
                "Start it with scripts/run_llama_server.sh.",
            ) from exc
        finally:
            logger.debug(
                "llm.stream_closed", elapsed_ms=round((time.perf_counter() - start) * 1000)
            )

    @staticmethod
    def _parse_stream(lines: Iterator[str]) -> Iterator[StreamEvent]:
        finished = False
        for line in lines:
            if not line.startswith("data:"):
                continue  # blank separators, comments, event names
            data = line[5:].strip()
            if data == "[DONE]":
                break
            chunk = json.loads(data)
            if "error" in chunk:
                raise LLMUnavailableError(
                    "The LLM server reported an error", details=chunk["error"]
                )
            choice = (chunk.get("choices") or [{}])[0]
            text = (choice.get("delta") or {}).get("content")
            if text:
                yield TokenDelta(text)
            reason = choice.get("finish_reason")
            if reason is not None:
                timings = chunk.get("timings") or {}
                usage = chunk.get("usage") or {}
                finished = True
                yield Completion(
                    finish_reason=reason,
                    prompt_tokens=_int(usage.get("prompt_tokens"))
                    or _sum(timings.get("prompt_n"), timings.get("cache_n")),
                    cached_tokens=_int(timings.get("cache_n")),
                    completion_tokens=_int(usage.get("completion_tokens"))
                    or _int(timings.get("predicted_n")),
                    prompt_ms=_float(timings.get("prompt_ms")),
                    generation_ms=_float(timings.get("predicted_ms")),
                    model=_basename(chunk.get("model")),
                )
        if not finished:
            raise LLMUnavailableError("The LLM stream ended before the answer was complete")

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._client.request(method, path, **kwargs)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(
                f"The LLM server at {self._base_url} is not reachable ({type(exc).__name__}). "
                "Start it with scripts/run_llama_server.sh.",
            ) from exc
        return response


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, int | float) else None


def _float(value: Any) -> float | None:
    return round(float(value), 2) if isinstance(value, int | float) else None


def _sum(*values: Any) -> int | None:
    numbers = [int(v) for v in values if isinstance(v, int | float)]
    return sum(numbers) if numbers else None


def _basename(path: Any) -> str | None:
    """Model file name only: llama-server reports the full local path."""
    return str(path).rsplit("/", 1)[-1] if path else None
