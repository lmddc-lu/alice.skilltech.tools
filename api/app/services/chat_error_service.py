"""Recording of failed chat completions for the admin panel.

A chat stream fails after uvicorn has already sent a 200, so neither the
status code nor the request metrics show it. Each failure is stored as a
``ChatCompletionError`` row instead: metadata only, never the conversation.
"""

import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlmodel import Session

from app.core.db import engine
from app.models.enums import ChatEndpoint, ChatErrorKind
from app.models.tables import ChatCompletionError
from app.repositories.chat_error import ChatCompletionErrorRepository

logger = logging.getLogger(__name__)

# upstream error bodies can be long tracebacks; the head is enough to triage
MESSAGE_MAX_CHARS = 500


def classify_chat_error(error: Exception) -> ChatErrorKind:
    """Map a chat failure to a coarse kind.

    ``rag_service`` turns transport errors into ``HTTPException``: 504 for a
    timeout, 503 when the pipeline is unreachable, and a 500 chained to the
    original error for anything unexpected. An ``HTTPException`` without a
    cause comes from an error response of the pipeline itself.
    """
    if isinstance(error, HTTPException):
        if error.status_code == 504:
            return ChatErrorKind.TIMEOUT
        if error.status_code == 503:
            return ChatErrorKind.UNAVAILABLE
        if error.__cause__ is None and error.__context__ is None:
            return ChatErrorKind.UPSTREAM_ERROR
        return ChatErrorKind.INTERNAL
    if isinstance(error, httpx.TimeoutException):
        return ChatErrorKind.TIMEOUT
    if isinstance(error, httpx.ConnectError):
        return ChatErrorKind.UNAVAILABLE
    return ChatErrorKind.INTERNAL


def build_chat_error(
    error: Exception,
    chatbot_id: UUID,
    endpoint: ChatEndpoint,
    duration_ms: int,
) -> ChatCompletionError:
    """The row describing ``error``.

    ``exception_type`` names the original error when ``error`` wraps one, so
    a generic 500 still shows what actually failed.
    """
    cause = error.__cause__ or error.__context__
    message = str(error.detail) if isinstance(error, HTTPException) else str(error)
    if cause is not None:
        # httpx timeouts often carry an empty message
        cause_text = f": {cause}" if str(cause) else ""
        message = f"{message} ({type(cause).__name__}{cause_text})"
    return ChatCompletionError(
        chatbot_id=chatbot_id,
        endpoint=endpoint,
        error_kind=classify_chat_error(error),
        status_code=error.status_code if isinstance(error, HTTPException) else None,
        exception_type=type(cause if cause is not None else error).__name__[:128],
        message=message[:MESSAGE_MAX_CHARS],
        duration_ms=duration_ms,
    )


async def record_chat_completion_errors(
    stream: AsyncIterator[bytes],
    chatbot_id: UUID,
    endpoint: ChatEndpoint,
) -> AsyncGenerator[bytes]:
    """Yield from ``stream``; on failure store a ``ChatCompletionError`` and re-raise.

    Wrap it in ``stream_with_error_reporting``, which turns the re-raised
    error into the client's SSE error event. A client disconnect cancels the
    stream with a ``BaseException`` and is not recorded. The row is written
    in its own session: the request session may be mid-transaction.
    """
    started = time.monotonic()
    try:
        async for chunk in stream:
            yield chunk
    except Exception as error:
        duration_ms = int((time.monotonic() - started) * 1000)
        row = build_chat_error(error, chatbot_id, endpoint, duration_ms)
        with Session(engine) as session:
            ChatCompletionErrorRepository(session).add(row)
        logger.info(
            "Recorded chat completion error",
            extra={
                "chatbot_id": str(chatbot_id),
                "endpoint": endpoint.value,
                "error_kind": row.error_kind,
            },
        )
        raise
