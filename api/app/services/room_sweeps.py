"""Periodic work on supervised sessions, called by the scheduler.

Both sweeps are plain async functions over a DB session and an event bus so
they can be tested without APScheduler. The scheduler wraps them in advisory
locks and metrics.
"""

import logging
from datetime import UTC, datetime

from pydantic import BaseModel
from sqlmodel import Session

from app.core.event_bus import EventBus
from app.core.metrics import SUPERVISED_ROOM_SUMMARIES
from app.models.enums import (
    InterfaceLanguage,
    RoomMessageRole,
    RoomSummaryStatus,
    SupervisedEventKind,
)
from app.models.tables import SessionRoom
from app.repositories.supervised import (
    SessionRoomRepository,
    SupervisedSessionRepository,
)
from app.services.summary_service import (
    SummaryGenerationError,
    render_flag_summary,
    render_transcript,
    room_label,
    summarize_transcript,
)
from app.services.supervised_events import publish_room_event, publish_session_event

logger = logging.getLogger(__name__)

# whole transcript of one room; rooms are bounded by the session length
TRANSCRIPT_READ_LIMIT = 100_000


class SweepResult(BaseModel):
    done: int
    failed: int
    retried: int


async def end_expired_sessions(db: Session, now: datetime, bus: EventBus) -> int:
    """End every active session whose end time has passed. Returns how many."""
    sessions = SupervisedSessionRepository(db)
    expired = sessions.list_expired_active(now)
    for session_row in expired:
        changed = sessions.mark_ended(session_row, now)
        for room in changed:
            await publish_room_event(
                bus, SupervisedEventKind.ROOM, session_row.id, room.id, None, None
            )
        await publish_session_event(bus, SupervisedEventKind.SESSION, session_row.id)
        logger.info(
            "Supervised session ended by schedule",
            extra={"session_id": str(session_row.id), "rooms_closed": len(changed)},
        )
    return len(expired)


async def _summarize_room(
    db: Session, room: SessionRoom, now: datetime, max_attempts: int
) -> str:
    """Summarise one room and purge its transcript. Returns the outcome label
    (``done``, ``failed`` or ``retried``)."""
    rooms = SessionRoomRepository(db)
    session_row = SupervisedSessionRepository(db).get(room.session_id)
    if session_row is None:
        # the session vanished under us; nothing to summarise for
        rooms.store_summary(room, None, now)
        rooms.delete_transcript(room, now)
        return "done"

    messages = rooms.list_messages(room.id, 0, TRANSCRIPT_READ_LIMIT)
    # Without a student line there is nothing to report on (only the opening
    # question or teacher notes), and the LLM would make up an exchange.
    if not any(m.role == RoomMessageRole.STUDENT for m in messages):
        rooms.store_summary(room, None, now)
        rooms.delete_transcript(room, now)
        return "done"

    try:
        summary = await summarize_transcript(
            render_transcript(messages),
            InterfaceLanguage(session_row.language),
            room_label(room),
            render_flag_summary(rooms.list_flags(room.id)),
        )
    except SummaryGenerationError as error:
        rooms.record_summary_failure(room, error.code, max_attempts, now)
        if room.summary_status == RoomSummaryStatus.FAILED:
            # the deletion promise outranks the summary: purge anyway
            rooms.delete_transcript(room, now)
            logger.error(
                "Room summary given up, transcript deleted without summary",
                extra={
                    "room_id": str(room.id),
                    "attempts": room.summary_attempts,
                    "error_code": error.code.value,
                    "detail": error.detail,
                },
            )
            return "failed"
        logger.warning(
            "Room summary attempt failed, will retry",
            extra={
                "room_id": str(room.id),
                "attempts": room.summary_attempts,
                "error_code": error.code.value,
                "detail": error.detail,
            },
        )
        return "retried"

    rooms.store_summary(room, summary.model_dump_json(), now)
    rooms.delete_transcript(room, now)
    return "done"


async def process_pending_summaries(
    db: Session,
    now: datetime,
    bus: EventBus,
    max_attempts: int,
    batch_size: int,
) -> SweepResult:
    """Summarise closed rooms, oldest closure first.

    A room is summarised on the first sweep after it closes. An answer still
    streaming at that moment is dropped, since a closed room refuses new
    lines; a teacher who wants it kept pauses the room before closing it.
    """
    rooms = SessionRoomRepository(db)
    pending = rooms.list_pending_summaries(batch_size)
    result = SweepResult(done=0, failed=0, retried=0)
    for room in pending:
        outcome = await _summarize_room(db, room, now, max_attempts)
        SUPERVISED_ROOM_SUMMARIES.labels(outcome=outcome).inc()
        if outcome == "done":
            result.done += 1
        elif outcome == "failed":
            result.failed += 1
        else:
            result.retried += 1
        await publish_room_event(
            bus, SupervisedEventKind.ROOM, room.session_id, room.id, None, None
        )
    return result


def utc_now() -> datetime:
    return datetime.now(UTC)
