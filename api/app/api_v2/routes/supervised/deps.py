"""Dependencies of the supervised-sessions endpoints.

Teacher endpoints load the session and check the actor is its owner or an
admin. The student join page resolves a typed access code to a session (and
its room in named mode); the other student endpoints load the room from its
join code and, where a credential is needed, verify the room cookie. The room dependency never
touches the teacher ``token`` cookie, so a student page cannot log a teacher
out of the same browser.
"""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from app.api_v2.deps import SessionDep, UserDep
from app.core.config import settings
from app.core.event_bus import EventBus, build_event_bus
from app.models.enums import RoomAccessErrorCode
from app.models.tables import Chatbot, SessionRoom, SupervisedSession
from app.repositories.chatbot import ChatbotRepository
from app.repositories.supervised import (
    SessionRoomRepository,
    SupervisedSessionRepository,
)
from app.repositories.user import UserRepository
from app.services.room_auth import room_cookie_name, verify_room_token
from app.services.supervised_service import RoomAccessError, normalize_access_code


def room_access_http_error(error: RoomAccessError) -> HTTPException:
    """The HTTP shape of a refused student action: a translatable code."""
    return HTTPException(
        status_code=error.http_status, detail={"code": error.code.value}
    )


def load_session_for_actor(
    session_id: UUID, db: SessionDep, user: UserDep
) -> SupervisedSession:
    """The session, if the current user owns it or is an admin."""
    session_row = SupervisedSessionRepository(db).get(session_id)
    if session_row is None:
        raise HTTPException(status_code=404, detail="Supervised session not found")
    if session_row.owner_id != user.id and not UserRepository(db).is_admin(user):
        raise HTTPException(
            status_code=403, detail="You don't have access to this session"
        )
    return session_row


ActorSessionDep = Annotated[SupervisedSession, Depends(load_session_for_actor)]


class RoomContext(BaseModel):
    """A room with its session and the chatbot it runs on (None once the
    chatbot has been deleted)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    room: SessionRoom
    session: SupervisedSession
    chatbot: Chatbot | None


def load_room_public(join_code: str, db: SessionDep) -> RoomContext:
    room = SessionRoomRepository(db).get_by_join_code(join_code)
    if room is None:
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.ROOM_NOT_FOUND, 404)
        )
    session_row = SupervisedSessionRepository(db).get(room.session_id)
    if session_row is None:
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.ROOM_NOT_FOUND, 404)
        )
    chatbot = (
        ChatbotRepository(db).get(session_row.chatbot_id)
        if session_row.chatbot_id is not None
        else None
    )
    return RoomContext(room=room, session=session_row, chatbot=chatbot)


RoomPublicDep = Annotated[RoomContext, Depends(load_room_public)]


class EntryTarget(BaseModel):
    """What a typed access code leads to: a named-mode room code gives the
    room, an open-mode session code gives only the session."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    session: SupervisedSession
    chatbot: Chatbot | None
    room: SessionRoom | None


def load_entry_target(access_code: str, db: SessionDep) -> EntryTarget:
    code = normalize_access_code(access_code)
    sessions = SupervisedSessionRepository(db)
    room = SessionRoomRepository(db).get_by_access_code(code)
    session_row = (
        sessions.get(room.session_id)
        if room is not None
        else sessions.get_by_access_code(code)
    )
    if session_row is None:
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.ROOM_NOT_FOUND, 404)
        )
    chatbot = (
        ChatbotRepository(db).get(session_row.chatbot_id)
        if session_row.chatbot_id is not None
        else None
    )
    return EntryTarget(session=session_row, chatbot=chatbot, room=room)


def held_entry_room(request: Request, target: EntryTarget) -> SessionRoom | None:
    """The room of this code that this browser already holds: the named room,
    or any room of the open session."""
    candidates = [target.room] if target.room is not None else target.session.rooms
    return next((r for r in candidates if holds_room_binding(request, r)), None)


def room_token_from_request(request: Request, join_code: str) -> str | None:
    return request.cookies.get(room_cookie_name(join_code))


def holds_room_binding(request: Request, room: SessionRoom) -> bool:
    """Whether this browser's cookie is the room's current credential."""
    try:
        verify_room_token(room_token_from_request(request, room.join_code), room)
    except RoomAccessError:
        return False
    return True


def require_bound_room(request: Request, join_code: str, db: SessionDep) -> RoomContext:
    ctx = load_room_public(join_code, db)
    try:
        verify_room_token(room_token_from_request(request, join_code), ctx.room)
    except RoomAccessError as error:
        raise room_access_http_error(error) from error
    return ctx


RoomBoundDep = Annotated[RoomContext, Depends(require_bound_room)]


_event_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    """One bus per process, built on first use from ``EVENT_BUS_URL``."""
    global _event_bus
    if _event_bus is None:
        _event_bus = build_event_bus(settings.EVENT_BUS_URL)
    return _event_bus


EventBusDep = Annotated[EventBus, Depends(get_event_bus)]
