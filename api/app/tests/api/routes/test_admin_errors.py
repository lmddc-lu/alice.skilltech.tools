"""A failed chat stream is recorded and shows up in ``GET /admin/errors``.

The stream fails after the 200 has been sent, so the recorder is the only
trace of it outside the logs. The client still gets the generic SSE error.
"""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.api_v2.routes.admin.errors import get_errors
from app.models.enums import ChatEndpoint, ChatErrorKind
from app.models.tables import User
from app.services import chat_error_service
from app.services.chat_error_service import record_chat_completion_errors
from app.services.stream_guard import stream_with_error_reporting
from app.tests.supervised_factories import make_chatbot


async def test_failed_chat_stream_is_listed_for_admins(
    db: Session,
    test_engine: Engine,
    test_user: User,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chat_error_service, "engine", test_engine)
    chatbot = make_chatbot(db, test_user)

    async def timing_out_stream() -> AsyncIterator[bytes]:
        yield b"data: partial\n"
        try:
            raise httpx.ReadTimeout("read timed out")
        except httpx.TimeoutException:
            raise HTTPException(status_code=504, detail="Request to Hayhooks timed out")

    chunks = [
        chunk
        async for chunk in stream_with_error_reporting(
            record_chat_completion_errors(
                timing_out_stream(), chatbot.id, ChatEndpoint.CHAT
            ),
            "test",
        )
    ]

    assert chunks[0] == b"data: partial\n"
    assert b"stream_error" in chunks[-1]

    errors = get_errors(db, admin_user, hours=24, limit=50)

    assert errors.summary.chat_errors == 1
    assert errors.summary.chat_errors_by_kind == {ChatErrorKind.TIMEOUT: 1}
    [chat] = errors.chats
    assert chat.chatbot is not None
    assert chat.chatbot.name == chatbot.name
    assert chat.endpoint == ChatEndpoint.CHAT
    assert chat.status_code == 504
    assert chat.exception_type == "ReadTimeout"
    assert chat.message == "Request to Hayhooks timed out (ReadTimeout: read timed out)"


async def test_client_disconnect_is_not_recorded(
    db: Session,
    test_engine: Engine,
    test_user: User,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chat_error_service, "engine", test_engine)
    chatbot = make_chatbot(db, test_user)

    async def endless_stream() -> AsyncIterator[bytes]:
        while True:
            yield b"data: token\n"

    stream = record_chat_completion_errors(
        endless_stream(), chatbot.id, ChatEndpoint.CHAT
    )
    await anext(stream)
    # starlette closes the generator when the client goes away
    await stream.aclose()

    assert get_errors(db, admin_user, hours=24, limit=50).chats == []
