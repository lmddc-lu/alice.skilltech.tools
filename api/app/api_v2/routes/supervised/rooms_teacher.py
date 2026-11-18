"""Teacher endpoints on one room of a supervised session.

- ``POST .../rooms/{room_id}/pause`` | ``/resume`` | ``/close``
- ``POST .../rooms/{room_id}/reset-access``: detach the bound device
- ``GET  .../rooms/{room_id}/messages``: the redacted transcript
- ``POST .../rooms/{room_id}/messages``: send a message as the teacher
- ``GET  .../rooms/{room_id}/flags`` and ``POST .../flags/{flag_id}/dismiss``
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, Query

from app.api_v2.deps import SessionDep
from app.models.enums import (
    PiiChoice,
    RoomAccessErrorCode,
    RoomMessageRole,
    SessionRoomStatus,
    SupervisedEventKind,
    SupervisedSessionStatus,
)
from app.models.tables import RoomMessage, SessionRoom, SupervisedSession
from app.repositories.supervised import SessionRoomRepository, TranscriptPurgedError
from app.services.pii_filter_service import redact_text
from app.services.supervised_events import publish_room_event
from app.services.supervised_service import effective_session_status, unmask_room_name

from .deps import ActorSessionDep, EventBusDep
from .presenters import flag_to_out, message_to_out, room_to_out
from .router import router
from .schemas import RoomFlagOut, RoomMessageOut, RoomOut, TeacherMessageCreate

TRANSCRIPT_PAGE_LIMIT = 1000


def _room_in_session(
    session_row: SupervisedSession, room_id: UUID, db: SessionDep
) -> SessionRoom:
    room = SessionRoomRepository(db).get(room_id)
    if room is None or room.session_id != session_row.id:
        raise HTTPException(status_code=404, detail="Room not found in this session")
    return room


def _require_live(session_row: SupervisedSession, now: datetime) -> None:
    if effective_session_status(session_row, now) == SupervisedSessionStatus.ENDED:
        raise HTTPException(status_code=409, detail="Session has ended")


async def _room_out(room: SessionRoom, db: SessionDep, bus: EventBusDep) -> RoomOut:
    connected = await bus.present_rooms([room.id])
    highlights = SessionRoomRepository(db).list_highlights([room.id])[room.id]
    return room_to_out(room, room.id in connected, highlights)


async def _transition(
    session_row: SupervisedSession,
    room_id: UUID,
    db: SessionDep,
    bus: EventBusDep,
    allowed_from: frozenset[SessionRoomStatus],
    to_status: SessionRoomStatus,
) -> RoomOut:
    now = datetime.now(UTC)
    _require_live(session_row, now)
    room = _room_in_session(session_row, room_id, db)
    if SessionRoomStatus(room.status) not in allowed_from:
        raise HTTPException(
            status_code=409, detail=f"Room is {room.status}, cannot become {to_status}"
        )
    SessionRoomRepository(db).set_status(room, to_status, now)
    await publish_room_event(
        bus, SupervisedEventKind.ROOM, session_row.id, room.id, None, None
    )
    return await _room_out(room, db, bus)


@router.post("/supervised-sessions/{session_id}/rooms/{room_id}/pause")
async def pause_room(
    session_row: ActorSessionDep, room_id: UUID, db: SessionDep, bus: EventBusDep
) -> RoomOut:
    return await _transition(
        session_row,
        room_id,
        db,
        bus,
        frozenset({SessionRoomStatus.OPEN}),
        SessionRoomStatus.PAUSED,
    )


@router.post("/supervised-sessions/{session_id}/rooms/{room_id}/resume")
async def resume_room(
    session_row: ActorSessionDep, room_id: UUID, db: SessionDep, bus: EventBusDep
) -> RoomOut:
    return await _transition(
        session_row,
        room_id,
        db,
        bus,
        frozenset({SessionRoomStatus.PAUSED}),
        SessionRoomStatus.OPEN,
    )


@router.post("/supervised-sessions/{session_id}/rooms/{room_id}/close")
async def close_room(
    session_row: ActorSessionDep, room_id: UUID, db: SessionDep, bus: EventBusDep
) -> RoomOut:
    """Close is terminal: the room gets its summary and loses its transcript."""
    return await _transition(
        session_row,
        room_id,
        db,
        bus,
        frozenset({SessionRoomStatus.OPEN, SessionRoomStatus.PAUSED}),
        SessionRoomStatus.CLOSED,
    )


@router.post("/supervised-sessions/{session_id}/rooms/{room_id}/reset-access")
async def reset_room_access(
    session_row: ActorSessionDep, room_id: UUID, db: SessionDep, bus: EventBusDep
) -> RoomOut:
    """Detach the device holding the room so another one can join with the
    same link. The current device is told its access was revoked."""
    now = datetime.now(UTC)
    _require_live(session_row, now)
    room = _room_in_session(session_row, room_id, db)
    SessionRoomRepository(db).reset_binding(room)
    await publish_room_event(
        bus, SupervisedEventKind.ACCESS_REVOKED, session_row.id, room.id, None, None
    )
    return await _room_out(room, db, bus)


@router.get("/supervised-sessions/{session_id}/rooms/{room_id}/messages")
def list_room_messages(
    session_row: ActorSessionDep,
    room_id: UUID,
    db: SessionDep,
    after_seq: int = Query(default=0, ge=0),
) -> list[RoomMessageOut]:
    """The redacted transcript, oldest first, from ``after_seq`` on."""
    room = _room_in_session(session_row, room_id, db)
    if room.transcript_deleted_at is not None:
        raise HTTPException(
            status_code=410,
            detail={"code": RoomAccessErrorCode.TRANSCRIPT_DELETED.value},
        )
    messages = SessionRoomRepository(db).list_messages(
        room.id, after_seq, TRANSCRIPT_PAGE_LIMIT
    )
    return [message_to_out(m) for m in messages]


@router.post(
    "/supervised-sessions/{session_id}/rooms/{room_id}/messages", status_code=201
)
async def send_teacher_message(
    session_row: ActorSessionDep,
    room_id: UUID,
    body: TeacherMessageCreate,
    db: SessionDep,
    bus: EventBusDep,
) -> RoomMessageOut:
    """Post a message the student sees as coming from the teacher.

    Redacted like student messages (a teacher may type a student's name) but
    never flagged, except for the room's own name, which the student sees
    as typed. Fed to the LLM through the system prompt from the student's next
    turn, with the room name masked again there."""
    now = datetime.now(UTC)
    _require_live(session_row, now)
    room = _room_in_session(session_row, room_id, db)
    if room.status == SessionRoomStatus.CLOSED:
        raise HTTPException(status_code=409, detail="Room is closed")
    redacted, mapping = await redact_text(body.content.strip(), PiiChoice.MASK)
    content = unmask_room_name(redacted, mapping, room.name)
    try:
        message: RoomMessage = SessionRoomRepository(db).append_message(
            room.id, RoomMessageRole.TEACHER, content, now
        )
    except TranscriptPurgedError as error:
        raise HTTPException(status_code=409, detail="Room is closed") from error
    await publish_room_event(
        bus,
        SupervisedEventKind.MESSAGE,
        session_row.id,
        room.id,
        message.id,
        message.seq,
    )
    return message_to_out(message)


def _flags_out(db: SessionDep, room: SessionRoom) -> list[RoomFlagOut]:
    repo = SessionRoomRepository(db)
    seq_by_message = {
        m.id: m.seq for m in repo.list_messages(room.id, 0, TRANSCRIPT_PAGE_LIMIT)
    }
    return [
        flag_to_out(
            flag, seq_by_message.get(flag.message_id) if flag.message_id else None
        )
        for flag in repo.list_flags(room.id)
    ]


@router.get("/supervised-sessions/{session_id}/rooms/{room_id}/flags")
def list_room_flags(
    session_row: ActorSessionDep, room_id: UUID, db: SessionDep
) -> list[RoomFlagOut]:
    room = _room_in_session(session_row, room_id, db)
    return _flags_out(db, room)


@router.post(
    "/supervised-sessions/{session_id}/rooms/{room_id}/flags/{flag_id}/dismiss"
)
async def dismiss_room_flag(
    session_row: ActorSessionDep,
    room_id: UUID,
    flag_id: UUID,
    db: SessionDep,
    bus: EventBusDep,
) -> RoomOut:
    """Mark a flag as reviewed; it stays in the record but stops alerting."""
    room = _room_in_session(session_row, room_id, db)
    repo = SessionRoomRepository(db)
    flag = repo.get_flag(room.id, flag_id)
    if flag is None:
        raise HTTPException(status_code=404, detail="Flag not found")
    if flag.dismissed_at is None:
        repo.dismiss_flag(room, flag, datetime.now(UTC))
        await publish_room_event(
            bus, SupervisedEventKind.ROOM, session_row.id, room.id, None, None
        )
    return await _room_out(room, db, bus)
