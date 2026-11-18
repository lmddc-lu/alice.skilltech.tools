"""Live update streams (SSE) for supervised sessions.

- ``GET /supervised-sessions/{id}/events``: the teacher dashboard stream
- ``GET /rooms/{join_code}/events``: the student page stream

Both send a full ``snapshot`` first, then one named event per change, and a
``heartbeat`` event whenever nothing happened for the configured interval
(the global proxy drops connections idle for 90 s, and the browser watchdog
needs a real event to see, comments are invisible to ``EventSource``). Bus
messages only say what changed; every event body is re-read from Postgres in
a short-lived session, so these handlers never hold a pooled connection open
for the life of the stream.

The teacher stream runs until the client disconnects (summaries keep
arriving after the session ends). The student stream stops after telling
the student their room closed, the session ended, or their access was reset.
"""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from sqlmodel import Session

from app.api_v2.deps import get_current_user
from app.core.config import settings
from app.core.db import engine
from app.core.event_bus import BusMessage, EventBus, room_channel, session_channel
from app.models.enums import (
    FlagCategory,
    SessionRoomStatus,
    SupervisedEventKind,
    SupervisedSessionStatus,
)
from app.models.tables import RoomFlag, RoomMessage
from app.repositories.chatbot import ChatbotRepository
from app.repositories.supervised import (
    SessionRoomRepository,
    SupervisedSessionRepository,
)
from app.repositories.user import UserRepository
from app.services.sse_format import sse_event
from app.services.stream_guard import SSE_HEADERS, stream_with_error_reporting
from app.services.supervised_service import (
    effective_prompt_suggestions,
    effective_session_status,
)

from .deps import EventBusDep, require_bound_room
from .presenters import (
    flag_to_out,
    message_to_out,
    room_public_info,
    room_to_out,
    session_to_detail,
)
from .router import router
from .schemas import (
    EmptyEvent,
    HeartbeatEvent,
    RoomFlagEvent,
    RoomMessageEvent,
    RoomSnapshotEvent,
    RoomStatusEvent,
    SessionSnapshotEvent,
    SessionStatusEvent,
    StudentFlagNotice,
)

TRANSCRIPT_PAGE_LIMIT = 1000


def _heartbeat() -> bytes:
    return sse_event(
        SupervisedEventKind.HEARTBEAT, HeartbeatEvent(ts=datetime.now(UTC))
    )


# --- teacher ------------------------------------------------------------------


async def _authorize_teacher(request: Request, session_id: UUID) -> None:
    """Owner-or-admin check in a session that closes before streaming starts."""
    with Session(engine) as db:
        user = await get_current_user(request, Response(), db, None)
        session_row = SupervisedSessionRepository(db).get(session_id)
        if session_row is None:
            raise HTTPException(status_code=404, detail="Supervised session not found")
        if session_row.owner_id != user.id and not UserRepository(db).is_admin(user):
            raise HTTPException(
                status_code=403, detail="You don't have access to this session"
            )


async def _teacher_snapshot(session_id: UUID, bus: EventBus) -> bytes | None:
    now = datetime.now(UTC)
    with Session(engine) as db:
        session_row = SupervisedSessionRepository(db).get(session_id)
        if session_row is None:
            return None
        rooms = list(session_row.rooms)
        room_ids = [r.id for r in rooms]
        connected = await bus.present_rooms(room_ids)
        highlights = SessionRoomRepository(db).list_highlights(room_ids)
        chatbot = (
            ChatbotRepository(db).get(session_row.chatbot_id)
            if session_row.chatbot_id is not None
            else None
        )
        detail = session_to_detail(
            session_row, rooms, connected, highlights, now, chatbot
        )
    return sse_event(SupervisedEventKind.SNAPSHOT, SessionSnapshotEvent(session=detail))


async def _teacher_frame(message: BusMessage, bus: EventBus) -> bytes | None:
    now = datetime.now(UTC)
    with Session(engine) as db:
        if message.kind == SupervisedEventKind.SESSION:
            session_row = SupervisedSessionRepository(db).get(message.session_id)
            if session_row is None:
                return None
            return sse_event(
                SupervisedEventKind.SESSION,
                SessionStatusEvent(
                    status=effective_session_status(session_row, now),
                    ended_at=session_row.ended_at,
                ),
            )
        if message.room_id is None:
            return None
        if message.kind == SupervisedEventKind.MESSAGE and message.ref_id is not None:
            line = db.get(RoomMessage, message.ref_id)
            if line is None:
                return None
            return sse_event(
                SupervisedEventKind.MESSAGE,
                RoomMessageEvent(room_id=message.room_id, message=message_to_out(line)),
            )
        if message.kind == SupervisedEventKind.FLAG and message.ref_id is not None:
            flag = db.get(RoomFlag, message.ref_id)
            if flag is None:
                return None
            flagged = db.get(RoomMessage, flag.message_id) if flag.message_id else None
            return sse_event(
                SupervisedEventKind.FLAG,
                RoomFlagEvent(
                    room_id=message.room_id,
                    flag=flag_to_out(flag, flagged.seq if flagged else None),
                ),
            )
        rooms = SessionRoomRepository(db)
        room = rooms.get(message.room_id)
        if room is None:
            return None
        connected = await bus.present_rooms([room.id])
        highlights = rooms.list_highlights([room.id])[room.id]
        return sse_event(
            SupervisedEventKind.ROOM,
            room_to_out(room, room.id in connected, highlights),
        )


async def teacher_event_stream(
    session_id: UUID, bus: EventBus
) -> AsyncGenerator[bytes]:
    heartbeat_s = float(settings.SUPERVISED_SSE_HEARTBEAT_SECONDS)
    # Subscribed before the snapshot is read, so a change made in between is
    # in the snapshot, in a later event, or both; never lost.
    async with bus.subscribe(session_channel(session_id)) as subscription:
        snapshot = await _teacher_snapshot(session_id, bus)
        if snapshot is None:
            return
        yield snapshot
        while True:
            message = await subscription.next(heartbeat_s)
            if message is None:
                yield _heartbeat()
                continue
            frame = await _teacher_frame(message, bus)
            if frame is not None:
                yield frame


@router.get("/supervised-sessions/{session_id}/events")
async def session_events(
    request: Request, session_id: UUID, bus: EventBusDep
) -> StreamingResponse:
    """Dashboard stream: snapshot, then room, message, flag and session events."""
    await _authorize_teacher(request, session_id)
    return StreamingResponse(
        stream_with_error_reporting(
            teacher_event_stream(session_id, bus),
            f"session events (session={session_id})",
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


# --- student --------------------------------------------------------------------


def _student_snapshot(room_id: UUID) -> tuple[bytes | None, bool]:
    """The snapshot frame and whether the stream should stop right after it."""
    now = datetime.now(UTC)
    with Session(engine) as db:
        rooms = SessionRoomRepository(db)
        room = rooms.get(room_id)
        if room is None:
            return None, True
        session_row = SupervisedSessionRepository(db).get(room.session_id)
        if session_row is None:
            return None, True
        chatbot = (
            ChatbotRepository(db).get(session_row.chatbot_id)
            if session_row.chatbot_id is not None
            else None
        )
        info = room_public_info(room, session_row, chatbot, now, True)
        messages = [
            message_to_out(m)
            for m in rooms.list_messages(room.id, 0, TRANSCRIPT_PAGE_LIMIT)
        ]
    terminal = (
        info.status == SessionRoomStatus.CLOSED
        or info.session_status == SupervisedSessionStatus.ENDED
    )
    frame = sse_event(
        SupervisedEventKind.SNAPSHOT, RoomSnapshotEvent(room=info, messages=messages)
    )
    return frame, terminal


def _student_frame(message: BusMessage) -> tuple[bytes | None, bool]:
    """The frame for one bus message and whether it ends the stream."""
    now = datetime.now(UTC)
    if message.kind == SupervisedEventKind.ACCESS_REVOKED:
        return sse_event(SupervisedEventKind.ACCESS_REVOKED, EmptyEvent()), True
    if message.room_id is None:
        return None, False
    with Session(engine) as db:
        if message.kind == SupervisedEventKind.MESSAGE and message.ref_id is not None:
            line = db.get(RoomMessage, message.ref_id)
            if line is None:
                return None, False
            return (
                sse_event(
                    SupervisedEventKind.MESSAGE,
                    RoomMessageEvent(
                        room_id=message.room_id, message=message_to_out(line)
                    ),
                ),
                False,
            )
        if message.kind == SupervisedEventKind.FLAG and message.ref_id is not None:
            flag = db.get(RoomFlag, message.ref_id)
            flagged = (
                db.get(RoomMessage, flag.message_id)
                if flag is not None and flag.message_id is not None
                else None
            )
            if flag is None or flagged is None:
                return None, False
            return (
                sse_event(
                    SupervisedEventKind.FLAG,
                    StudentFlagNotice(
                        category=FlagCategory(flag.category), message_seq=flagged.seq
                    ),
                ),
                False,
            )
        if message.kind == SupervisedEventKind.ROOM:
            room = SessionRoomRepository(db).get(message.room_id)
            if room is None:
                return None, True
            session_row = SupervisedSessionRepository(db).get(room.session_id)
            if session_row is None:
                return None, True
            chatbot = (
                ChatbotRepository(db).get(session_row.chatbot_id)
                if session_row.chatbot_id is not None
                else None
            )
            status = SessionRoomStatus(room.status)
            session_status = effective_session_status(session_row, now)
            frame = sse_event(
                SupervisedEventKind.ROOM,
                RoomStatusEvent(
                    status=status,
                    session_status=session_status,
                    ends_at=session_row.ends_at,
                    prompt_suggestions=effective_prompt_suggestions(
                        session_row, chatbot
                    ),
                ),
            )
            terminal = (
                status == SessionRoomStatus.CLOSED
                or session_status == SupervisedSessionStatus.ENDED
            )
            return frame, terminal
    return None, False


async def student_event_stream(room_id: UUID, bus: EventBus) -> AsyncGenerator[bytes]:
    heartbeat_s = float(settings.SUPERVISED_SSE_HEARTBEAT_SECONDS)
    presence_ttl = settings.SUPERVISED_PRESENCE_TTL_SECONDS
    # Subscribed before the snapshot is read, as for the teacher stream.
    async with bus.subscribe(room_channel(room_id)) as subscription:
        snapshot, terminal = _student_snapshot(room_id)
        if snapshot is None:
            return
        yield snapshot
        if terminal:
            return
        await bus.mark_present(room_id, presence_ttl)
        while True:
            message = await subscription.next(heartbeat_s)
            if message is None:
                await bus.mark_present(room_id, presence_ttl)
                yield _heartbeat()
                continue
            frame, terminal = _student_frame(message)
            if frame is not None:
                yield frame
            if terminal:
                return


@router.get("/rooms/{join_code}/events")
async def room_events(
    request: Request, join_code: str, bus: EventBusDep
) -> StreamingResponse:
    """Student stream: snapshot, then messages (all roles), room status,
    flag notices and access revocation."""
    with Session(engine) as db:
        ctx = require_bound_room(request, join_code, db)
        room_id = ctx.room.id
    return StreamingResponse(
        stream_with_error_reporting(
            student_event_stream(room_id, bus), f"room events (room={room_id})"
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
