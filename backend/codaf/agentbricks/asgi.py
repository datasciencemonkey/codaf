"""In-process HTTP calls into the embedded ``DurableAgentServer`` (#182).

The adapter talks to the server only through its documented invocation API (``POST
/api/invocations``, ``GET /api/invocations/{id}``, ``GET /api/invocations/{id}/events``), called as
an ASGI app in this process: no socket, no network hop, and no reliance on library internals.
Streaming responses are delivered chunk by chunk (``httpx``'s ASGI transport buffers the whole body,
which would hide live SSE events).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from starlette.types import ASGIApp, Message

_NO_MORE = object()


@dataclass(slots=True)
class InProcessResponse:
    status: int
    headers: dict[str, str]
    chunks: AsyncIterator[bytes]

    async def read(self) -> bytes:
        return b"".join([chunk async for chunk in self.chunks])

    async def json(self) -> Any:
        return json.loads(await self.read())


@contextlib.asynccontextmanager
async def asgi_request(
    app: ASGIApp,
    method: str,
    path: str,
    *,
    query: str = "",
    json_body: Any = None,
    headers: dict[str, str] | None = None,
) -> AsyncIterator[InProcessResponse]:
    """Call ``app`` once; yield the response with a live body iterator. Exiting disconnects."""
    body = b"" if json_body is None else json.dumps(json_body).encode()
    raw_headers = [(b"content-type", b"application/json")] if json_body is not None else []
    raw_headers += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": query.encode(),
        "headers": raw_headers,
        "client": ("127.0.0.1", 0),
        "server": ("codaf-inprocess", 0),
        "state": {},
    }
    messages: asyncio.Queue[Message] = asyncio.Queue()
    disconnected = asyncio.Event()
    body_sent = False

    async def receive() -> Message:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        await messages.put(message)

    task = asyncio.create_task(app(scope, receive, send))

    async def next_message() -> Any:
        if not messages.empty():
            return messages.get_nowait()
        getter = asyncio.ensure_future(messages.get())
        await asyncio.wait({getter, task}, return_when=asyncio.FIRST_COMPLETED)
        if getter.done():
            return getter.result()
        getter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await getter
        if not messages.empty():
            return messages.get_nowait()
        task.result()  # re-raises an app error before the response finished
        return _NO_MORE

    try:
        start = await next_message()
        if start is _NO_MORE or start.get("type") != "http.response.start":
            raise RuntimeError("in-process ASGI app sent no response")

        async def chunks() -> AsyncIterator[bytes]:
            while True:
                message = await next_message()
                if message is _NO_MORE:
                    return
                if message.get("type") != "http.response.body":
                    continue
                if message.get("body"):
                    yield bytes(message["body"])
                if not message.get("more_body", False):
                    return

        yield InProcessResponse(
            status=int(start["status"]),
            headers={
                k.decode("latin1").lower(): v.decode("latin1") for k, v in start.get("headers", [])
            },
            chunks=chunks(),
        )
    finally:
        disconnected.set()
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task


async def iter_sse(chunks: AsyncIterator[bytes]) -> AsyncIterator[dict[str, Any]]:
    """Parse ``id:``/``event:``/``data:`` SSE frames; ``data`` is JSON-decoded."""
    buffer = ""
    async for chunk in chunks:
        buffer += chunk.decode("utf-8")
        while "\n\n" in buffer:
            frame, buffer = buffer.split("\n\n", 1)
            event: dict[str, Any] = {}
            data_lines: list[str] = []
            for line in frame.split("\n"):
                if line.startswith(":") or ":" not in line:
                    continue
                field, value = line.split(":", 1)
                value = value[1:] if value.startswith(" ") else value
                if field == "data":
                    data_lines.append(value)
                elif field in {"id", "event"}:
                    event[field] = value
            if data_lines:
                event["data"] = json.loads("\n".join(data_lines))
            if event:
                yield event
