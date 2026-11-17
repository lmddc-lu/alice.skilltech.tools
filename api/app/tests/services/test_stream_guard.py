"""Tests for the SSE streaming error guard.

Uvicorn commits the status code when streaming starts, so an exception
inside a streaming generator can never become an error response. The guard
must turn such failures into a final SSE error event instead of a silently
dead stream, passing healthy streams through untouched.
"""

import json
from collections.abc import AsyncIterator

from fastapi import HTTPException
from pydantic import TypeAdapter

from app.services.stream_guard import stream_with_error_reporting


async def _collect(stream: AsyncIterator[bytes]) -> list[bytes]:
    return [chunk async for chunk in stream]


_ERROR_EVENT = TypeAdapter(dict[str, dict[str, str]])


def _parse_error_event(chunk: bytes) -> dict[str, dict[str, str]]:
    line = chunk.decode("utf-8").strip()
    assert line.startswith("data: ")
    return _ERROR_EVENT.validate_python(json.loads(line[len("data: ") :]))


async def test_healthy_stream_passes_through_unchanged() -> None:
    async def stream() -> AsyncIterator[bytes]:
        yield b"data: one\n"
        yield b"data: two\n"

    chunks = await _collect(stream_with_error_reporting(stream(), "test"))

    assert chunks == [b"data: one\n", b"data: two\n"]


async def test_http_exception_becomes_generic_error_event() -> None:
    # HTTPException.detail can carry raw upstream response bodies, so the
    # event must use a generic message instead of forwarding it
    async def stream() -> AsyncIterator[bytes]:
        yield b"data: partial\n"
        raise HTTPException(
            status_code=502, detail="Hayhooks API error: internal traceback"
        )

    chunks = await _collect(stream_with_error_reporting(stream(), "test"))

    assert chunks[0] == b"data: partial\n"
    event = _parse_error_event(chunks[1])
    assert event["error"]["type"] == "stream_error"
    assert "internal traceback" not in event["error"]["message"]


async def test_error_event_ends_with_sse_dispatch_boundary() -> None:
    # without the trailing blank line, spec-compliant SSE parsers discard
    # the final event at end of stream and never see the error
    async def stream() -> AsyncIterator[bytes]:
        raise RuntimeError("boom")
        yield b""

    chunks = await _collect(stream_with_error_reporting(stream(), "test"))

    assert chunks[0].endswith(b"\n\n")


async def test_unexpected_exception_becomes_generic_error_event() -> None:
    async def stream() -> AsyncIterator[bytes]:
        raise RuntimeError("internal detail that must not leak")
        yield b""

    chunks = await _collect(stream_with_error_reporting(stream(), "test"))

    assert len(chunks) == 1
    event = _parse_error_event(chunks[0])
    assert event["error"]["type"] == "stream_error"
    assert "internal detail" not in event["error"]["message"]
