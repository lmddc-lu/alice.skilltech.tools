"""Teacher endpoints on a whole supervised session.

- ``POST /supervised-sessions``: create a session and its rooms in one call
- ``GET  /supervised-sessions``: the caller's live and past sessions
- ``GET  /supervised-sessions/{id}``: dashboard snapshot
- ``POST /supervised-sessions/{id}/end``: end the session, close every room
- ``POST /supervised-sessions/{id}/rooms/pause`` and ``/rooms/resume``:
  pause or resume every room at once
- ``PUT  /supervised-sessions/{id}/welcome``: change what students see on
  entering a room
"""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request

from app.api_v2.deps import SessionDep, UserDep
from app.core.config import settings
from app.core.rate_limit import limiter
from app.models.enums import (
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedEventKind,
    SupervisedSessionStatus,
)
from app.models.tables import SessionRoom, SupervisedSession
from app.repositories.chatbot import ChatbotRepository
from app.repositories.supervised import (
    SessionRoomRepository,
    SupervisedSessionRepository,
)
from app.repositories.user import UserRepository
from app.services.chatbot_service import dump_opening_question, dump_prompt_suggestions
from app.services.supervised_events import publish_room_event, publish_session_event
from app.services.supervised_service import (
    RoomsSpec,
    SupervisedValidationError,
    effective_session_status,
    expand_room_names,
    generate_access_code,
    generate_join_code,
    validate_ends_at,
)

from .deps import ActorSessionDep, EventBusDep
from .presenters import session_to_detail, session_to_summary
from .router import router
from .schemas import (
    SessionWelcome,
    SupervisedSessionCreate,
    SupervisedSessionDetail,
    SupervisedSessionSummary,
)

# Fresh codes tried per needed code before giving up. With 32^6 possible
# codes, even one collision is rare.
MAX_ACCESS_CODE_ATTEMPTS = 10


class AccessCodeGenerationError(RuntimeError):
    """No unused access code was found within the attempt budget."""


def _new_access_codes(repo: SupervisedSessionRepository, count: int) -> list[str]:
    """``count`` distinct generated codes that no session or room uses yet."""
    codes: list[str] = []
    for _ in range(count):
        for _ in range(MAX_ACCESS_CODE_ATTEMPTS):
            candidate = generate_access_code()
            if candidate not in codes and not repo.access_code_in_use(candidate):
                codes.append(candidate)
                break
        else:
            raise AccessCodeGenerationError(
                f"No unused access code after {MAX_ACCESS_CODE_ATTEMPTS} attempts"
            )
    return codes


@dataclass(frozen=True)
class _WelcomeColumns:
    """The session columns that store the welcome settings."""

    prompt_suggestions: str | None
    opening_question_source: str
    opening_question: str | None


def _welcome_columns(welcome: SessionWelcome) -> _WelcomeColumns:
    return _WelcomeColumns(
        prompt_suggestions=(
            dump_prompt_suggestions(welcome.prompt_suggestions)
            if welcome.prompt_suggestions is not None
            else None
        ),
        opening_question_source=welcome.opening_question_source,
        opening_question=(
            dump_opening_question(welcome.opening_question)
            if welcome.opening_question is not None
            else None
        ),
    )


async def _detail(
    session_row: SupervisedSession, db: SessionDep, bus: EventBusDep, now: datetime
) -> SupervisedSessionDetail:
    """The dashboard snapshot of a session, with presence and highlights."""
    room_ids = [r.id for r in session_row.rooms]
    connected = await bus.present_rooms(room_ids)
    highlights = SessionRoomRepository(db).list_highlights(room_ids)
    chatbot = (
        ChatbotRepository(db).get(session_row.chatbot_id)
        if session_row.chatbot_id is not None
        else None
    )
    return session_to_detail(
        session_row, session_row.rooms, connected, highlights, now, chatbot
    )


def _build_rooms(
    session_id: UUID, names: list[str | None], access_codes: list[str | None]
) -> list[SessionRoom]:
    return [
        SessionRoom(
            session_id=session_id,
            position=index + 1,
            name=name,
            join_code=generate_join_code(),
            access_code=access_code,
        )
        for index, (name, access_code) in enumerate(
            zip(names, access_codes, strict=True)
        )
    ]


@router.post("/supervised-sessions", status_code=201)
@limiter.limit("10/minute")
def create_supervised_session(
    request: Request,
    body: SupervisedSessionCreate,
    db: SessionDep,
    user: UserDep,
) -> SupervisedSessionDetail:
    """Create a session on one of the caller's chatbots with all its rooms.

    Named sessions get a generated code on every room, open sessions one
    generated code for the whole session."""
    chatbot = ChatbotRepository(db).get(body.chatbot_id)
    if chatbot is None:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    if chatbot.owner_id != user.id and not UserRepository(db).is_admin(user):
        raise HTTPException(
            status_code=403, detail="You don't have permission to use this chatbot"
        )
    if not chatbot.enabled:
        raise HTTPException(status_code=400, detail="This chatbot is disabled")

    now = datetime.now(UTC)
    try:
        validate_ends_at(now, body.ends_at, settings.SUPERVISED_SESSION_MAX_HOURS)
        names = expand_room_names(
            body.identification_mode,
            RoomsSpec(count=body.rooms.count, names=body.rooms.names),
            settings.SUPERVISED_MAX_ROOMS_PER_SESSION,
        )
    except SupervisedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    repo = SupervisedSessionRepository(db)
    room_codes: list[str | None]
    if body.identification_mode == SessionIdentificationMode.NAMED:
        room_codes = list(_new_access_codes(repo, len(names)))
        session_code = None
    else:
        room_codes = [None] * len(names)
        session_code = _new_access_codes(repo, 1)[0]

    welcome = _welcome_columns(body.welcome)
    session_row = SupervisedSession(
        owner_id=user.id,
        chatbot_id=chatbot.id,
        chatbot_name=chatbot.name,
        title=body.title.strip(),
        identification_mode=body.identification_mode,
        language=body.language,
        status=SupervisedSessionStatus.ACTIVE,
        access_code=session_code,
        created_at=now,
        ends_at=body.ends_at.astimezone(UTC),
        prompt_suggestions=welcome.prompt_suggestions,
        opening_question_source=welcome.opening_question_source,
        opening_question=welcome.opening_question,
    )
    created = repo.create_with_rooms(
        session_row, _build_rooms(session_row.id, names, room_codes)
    )
    highlights = SessionRoomRepository(db).list_highlights(
        [r.id for r in created.rooms]
    )
    return session_to_detail(created, created.rooms, set(), highlights, now, chatbot)


@router.get("/supervised-sessions")
def list_supervised_sessions(
    db: SessionDep,
    user: UserDep,
    scope: Literal["mine", "all"] = "mine",
) -> list[SupervisedSessionSummary]:
    """The caller's sessions, newest first. Admins may ask for everyone's."""
    repo = SupervisedSessionRepository(db)
    if scope == "all":
        if not UserRepository(db).is_admin(user):
            raise HTTPException(status_code=403, detail="Admin privileges required")
        rows = repo.list_all()
    else:
        rows = repo.list_for_owner(user.id)
    now = datetime.now(UTC)
    chatbots = ChatbotRepository(db).get_many(
        {row.chatbot_id for row in rows if row.chatbot_id is not None}
    )
    return [
        session_to_summary(
            row,
            row.rooms,
            now,
            chatbots.get(row.chatbot_id) if row.chatbot_id is not None else None,
        )
        for row in rows
    ]


@router.get("/supervised-sessions/{session_id}")
async def get_supervised_session(
    session_row: ActorSessionDep, db: SessionDep, bus: EventBusDep
) -> SupervisedSessionDetail:
    """Dashboard snapshot: configuration, rooms, counters and presence."""
    return await _detail(session_row, db, bus, datetime.now(UTC))


@router.post("/supervised-sessions/{session_id}/end")
async def end_supervised_session(
    session_row: ActorSessionDep, db: SessionDep, bus: EventBusDep
) -> SupervisedSessionDetail:
    """End the session now: every room closes and gets its summary."""
    now = datetime.now(UTC)
    if session_row.status == SupervisedSessionStatus.ENDED:
        raise HTTPException(status_code=409, detail="Session already ended")
    changed = SupervisedSessionRepository(db).mark_ended(session_row, now)
    for room in changed:
        await publish_room_event(
            bus, SupervisedEventKind.ROOM, session_row.id, room.id, None, None
        )
    await publish_session_event(bus, SupervisedEventKind.SESSION, session_row.id)
    return await _detail(session_row, db, bus, now)


async def _set_all_rooms(
    session_row: SupervisedSession,
    db: SessionDep,
    bus: EventBusDep,
    from_status: SessionRoomStatus,
    to_status: SessionRoomStatus,
) -> SupervisedSessionDetail:
    now = datetime.now(UTC)
    if effective_session_status(session_row, now) == SupervisedSessionStatus.ENDED:
        raise HTTPException(status_code=409, detail="Session has ended")
    rooms = SessionRoomRepository(db)
    for room in session_row.rooms:
        if room.status == from_status:
            rooms.set_status(room, to_status, now)
            await publish_room_event(
                bus, SupervisedEventKind.ROOM, session_row.id, room.id, None, None
            )
    return await _detail(session_row, db, bus, now)


@router.post("/supervised-sessions/{session_id}/rooms/pause")
async def pause_all_rooms(
    session_row: ActorSessionDep, db: SessionDep, bus: EventBusDep
) -> SupervisedSessionDetail:
    """Pause every open room ("Pause all")."""
    return await _set_all_rooms(
        session_row, db, bus, SessionRoomStatus.OPEN, SessionRoomStatus.PAUSED
    )


@router.post("/supervised-sessions/{session_id}/rooms/resume")
async def resume_all_rooms(
    session_row: ActorSessionDep, db: SessionDep, bus: EventBusDep
) -> SupervisedSessionDetail:
    """Resume every paused room."""
    return await _set_all_rooms(
        session_row, db, bus, SessionRoomStatus.PAUSED, SessionRoomStatus.OPEN
    )


@router.put("/supervised-sessions/{session_id}/welcome")
async def update_session_welcome(
    body: SessionWelcome,
    session_row: ActorSessionDep,
    db: SessionDep,
    bus: EventBusDep,
) -> SupervisedSessionDetail:
    """Change the suggestions and opening question while the session runs.

    Open room pages get the new suggestions at once; the opening question
    applies to rooms entered from now on, since entered ones already have
    theirs as their first message."""
    now = datetime.now(UTC)
    if effective_session_status(session_row, now) == SupervisedSessionStatus.ENDED:
        raise HTTPException(status_code=409, detail="Session has ended")
    SupervisedSessionRepository(db).update(session_row, asdict(_welcome_columns(body)))
    for room in session_row.rooms:
        if room.status != SessionRoomStatus.CLOSED:
            await publish_room_event(
                bus, SupervisedEventKind.ROOM, session_row.id, room.id, None, None
            )
    return await _detail(session_row, db, bus, now)
