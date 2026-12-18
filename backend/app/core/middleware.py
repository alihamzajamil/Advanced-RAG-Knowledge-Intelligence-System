"""Request context middleware.

Implemented as plain ASGI middleware rather than Starlette's ``BaseHTTPMiddleware`` because the
latter buffers and wraps streaming responses, and answer generation streams tokens over SSE.

For every HTTP request it:

* accepts a well-formed ``X-Request-ID`` from the client or generates one;
* binds it to the logging context so every log line of the request carries it;
* exposes it on ``request.state.request_id`` and in the response header;
* sets ``X-Content-Type-Options: nosniff`` on every response;
* logs one summary line with method, path, status and duration;
* turns an unhandled exception into a JSON 500 that still carries the request id.
"""

from __future__ import annotations

import json
import re
import time
import uuid

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_body
from app.core.logging import get_logger

REQUEST_ID_HEADER = "x-request-id"
# Client-supplied ids end up in logs: accept only short, harmless tokens (no log injection).
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

logger = get_logger(__name__)


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == REQUEST_ID_HEADER.encode("latin-1"):
            candidate = value.decode("latin-1")
            return candidate if _VALID_REQUEST_ID.match(candidate) else None
    return None


class RequestContextMiddleware:
    """ASGI middleware adding request ids, access logging and a last-resort error response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        status_code = 500
        response_started = False
        start = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.encode("latin-1"), request_id.encode("latin-1")))
                # Never let a browser reinterpret a response (e.g. a Markdown report holding
                # document text) as HTML.
                headers.append((b"x-content-type-options", b"nosniff"))
                message["headers"] = headers
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception:
                logger.exception("http.unhandled_exception", path=scope.get("path"))
                if response_started:
                    # Headers are already on the wire (e.g. mid-stream); nothing safe to send.
                    raise
                await self._send_internal_error(send_with_request_id, request_id)
            finally:
                logger.info(
                    "http.request",
                    method=scope.get("method"),
                    path=scope.get("path"),
                    status=status_code,
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                )

    @staticmethod
    async def _send_internal_error(send: Send, request_id: str) -> None:
        body = json.dumps(
            error_body("internal_error", "An unexpected error occurred", request_id)
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 500,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
