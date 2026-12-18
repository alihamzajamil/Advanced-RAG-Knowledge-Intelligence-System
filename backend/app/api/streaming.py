"""Server-sent event responses that always clean up after themselves.

Starlette iterates a sync iterator in the threadpool. When the client disconnects, it cancels the
stream once the in-flight ``next()`` returns and then abandons the iterator without closing it.
The generator's ``finally`` blocks (record the turn as cancelled, close the LLM request so
llama-server stops generating) then run only whenever the garbage collector gets to it, or
never: a stopped answer stayed ``pending``. ``EventStreamResponse`` closes the generator as soon
as the response ends, however it ends.

Disconnects are noticed between events: while the LLM processes a long prompt nothing is sent,
so cleanup waits for the next event (at most the time to the first token).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Generator
from typing import cast

import anyio
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

_END = object()


def _next(events: Generator[str, None, None]) -> object:
    return next(events, _END)


class EventStreamResponse(StreamingResponse):
    def __init__(self, events: Generator[str, None, None]) -> None:
        self._events = events
        super().__init__(self._iterate(), media_type="text/event-stream", headers=SSE_HEADERS)

    async def _iterate(self) -> AsyncIterator[str]:
        while True:
            chunk = await anyio.to_thread.run_sync(_next, self._events)
            if chunk is _END:
                return
            yield cast("str", chunk)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Shielded: this also runs when the stream was cancelled by a disconnect.
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self._events.close)
