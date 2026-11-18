"""Row factories and request stubs shared by the supervised-session tests."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request
from pydantic import TypeAdapter
from sqlmodel import Session

from app.models.enums import (
    ChatbotPersonaType,
    InterfaceLanguage,
    KnowledgeBaseStatus,
    SessionIdentificationMode,
)
from app.models.tables import (
    Chatbot,
    KnowledgeBase,
    SessionRoom,
    SupervisedSession,
    User,
)
from app.repositories.supervised import SupervisedSessionRepository
from app.services.supervised_service import generate_access_code

NOW = datetime(2026, 9, 7, 14, 0, tzinfo=UTC)

_ERROR_DETAIL = TypeAdapter(dict[str, str])


def make_chatbot(db: Session, owner: User) -> Chatbot:
    kb = KnowledgeBase(
        name="Histoire KB", user_id=owner.id, status=KnowledgeBaseStatus.READY
    )
    db.add(kb)
    db.commit()
    db.refresh(kb)
    chatbot = Chatbot(
        name="Histoire",
        knowledge_base_id=kb.id,
        owner_id=owner.id,
        persona_type=ChatbotPersonaType.ASSISTANT,
    )
    db.add(chatbot)
    db.commit()
    db.refresh(chatbot)
    return chatbot


def make_session(
    db: Session,
    owner: User,
    chatbot: Chatbot | None,
    mode: SessionIdentificationMode,
    room_names: list[str | None],
    ends_in: timedelta,
) -> SupervisedSession:
    """Codes follow the creation rule: one per room in named mode, one for the
    session in open mode."""
    named = mode == SessionIdentificationMode.NAMED
    row = SupervisedSession(
        owner_id=owner.id,
        chatbot_id=chatbot.id if chatbot else None,
        chatbot_name=chatbot.name if chatbot else "Deleted bot",
        title="3eB mardi",
        identification_mode=mode,
        language=InterfaceLanguage.FR,
        access_code=None if named else generate_access_code(),
        created_at=datetime.now(UTC),
        ends_at=datetime.now(UTC) + ends_in,
    )
    rooms = [
        SessionRoom(
            session_id=row.id,
            position=i + 1,
            name=name,
            join_code=uuid.uuid4().hex[:10],
            access_code=generate_access_code() if named else None,
        )
        for i, name in enumerate(room_names)
    ]
    return SupervisedSessionRepository(db).create_with_rooms(row, rooms)


def make_request(
    method: str, path_params: dict[str, str], cookies: dict[str, str]
) -> Request:
    """A bare Starlette request: enough for cookie reading, path params and
    the rate limiter's key functions."""
    cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()
    headers = [(b"cookie", cookie_header)] if cookies else []
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "path_params": path_params,
    }
    return Request(scope)


def room_cookie_from_response(set_cookie_header: str) -> tuple[str, str]:
    """``(name, value)`` of the cookie a join response set."""
    first = set_cookie_header.split(";", 1)[0]
    name, value = first.split("=", 1)
    return name, value


def error_detail(error: HTTPException) -> dict[str, str]:
    """The ``{"code": ...}`` detail of a refusal. Starlette annotates
    ``detail`` as str, but FastAPI carries any JSON value there, so it is
    validated into a dict here."""
    return _ERROR_DETAIL.validate_python(error.detail)
