"""Persistence for supervised sessions, their rooms, messages and flags.

Counters on ``SessionRoom`` are updated in the same statements that change
the rows they count, so the live dashboard reads them without aggregating.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, update
from sqlmodel import Session, col, select

from app.models.enums import (
    FLAG_SEVERITY_ORDER,
    FlagCategory,
    FlagSeverity,
    RoomMessageRole,
    RoomSummaryErrorCode,
    RoomSummaryStatus,
    SessionRoomStatus,
    SupervisedSessionStatus,
)
from app.models.tables import RoomFlag, RoomMessage, SessionRoom, SupervisedSession
from app.repositories.base import BaseRepository


class TranscriptPurgedError(Exception):
    """Raised when a message is appended to a room whose transcript is being
    or has been replaced by its summary."""

    def __init__(self, room_id: UUID) -> None:
        super().__init__(f"Room {room_id} no longer accepts messages")
        self.room_id = room_id


@dataclass(frozen=True)
class RoomHighlights:
    """What the dashboard shows of a room beyond its counters: the newest
    undismissed flag (with the seq of the message it points at) and the
    student's newest message."""

    latest_flag: RoomFlag | None
    latest_flag_seq: int | None
    last_student_message: RoomMessage | None


class SupervisedSessionRepository(BaseRepository[SupervisedSession]):
    def __init__(self, session: Session):
        super().__init__(session, SupervisedSession)

    def create_with_rooms(
        self, session_row: SupervisedSession, rooms: list[SessionRoom]
    ) -> SupervisedSession:
        """Insert a session and its rooms in one transaction.

        The rooms must already carry ``session_row.id`` as their ``session_id``.
        """
        self.session.add(session_row)
        self.session.flush()
        for room in rooms:
            self.session.add(room)
        self.session.commit()
        self.session.refresh(session_row)
        return session_row

    def get_by_access_code(self, access_code: str) -> SupervisedSession | None:
        statement = select(SupervisedSession).where(
            col(SupervisedSession.access_code) == access_code
        )
        return self.session.exec(statement).first()

    def access_code_in_use(self, access_code: str) -> bool:
        """Whether a session or a room already carries this code. Codes share
        one namespace because the join page resolves both."""
        on_session = select(SupervisedSession.id).where(
            col(SupervisedSession.access_code) == access_code
        )
        on_room = select(SessionRoom.id).where(
            col(SessionRoom.access_code) == access_code
        )
        return (
            self.session.exec(on_session).first() is not None
            or self.session.exec(on_room).first() is not None
        )

    def list_for_owner(self, owner_id: UUID) -> list[SupervisedSession]:
        statement = (
            select(SupervisedSession)
            .where(col(SupervisedSession.owner_id) == owner_id)
            .order_by(col(SupervisedSession.created_at).desc())
        )
        return list(self.session.exec(statement))

    def list_all(self) -> list[SupervisedSession]:
        statement = select(SupervisedSession).order_by(
            col(SupervisedSession.created_at).desc()
        )
        return list(self.session.exec(statement))

    def list_expired_active(self, now: datetime) -> list[SupervisedSession]:
        """Sessions still marked active whose end time has passed."""
        statement = select(SupervisedSession).where(
            col(SupervisedSession.status) == SupervisedSessionStatus.ACTIVE,
            col(SupervisedSession.ends_at) <= now,
        )
        return list(self.session.exec(statement))

    def mark_ended(
        self, session_row: SupervisedSession, now: datetime
    ) -> list[SessionRoom]:
        """End a session: every room that is not closed yet becomes closed with
        a pending summary. Returns the rooms that changed."""
        changed: list[SessionRoom] = []
        for room in session_row.rooms:
            if room.status != SessionRoomStatus.CLOSED:
                _close_room(room, now)
                self.session.add(room)
                changed.append(room)
        session_row.status = SupervisedSessionStatus.ENDED
        session_row.ended_at = now
        self.session.add(session_row)
        self.session.commit()
        self.session.refresh(session_row)
        for room in changed:
            self.session.refresh(room)
        _complete_empty_rooms(self.session, changed, now)
        return changed


def _close_room(room: SessionRoom, now: datetime) -> None:
    room.status = SessionRoomStatus.CLOSED
    room.closed_at = now
    room.summary_status = RoomSummaryStatus.PENDING


def _complete_empty_rooms(db: Session, rooms: list[SessionRoom], now: datetime) -> None:
    """Store an empty summary right away for closed rooms without messages,
    instead of waiting for the summary sweep.

    Must run on rooms already committed as closed and refreshed: once the
    summary is pending, ``append_message`` refuses new lines, so a zero
    ``message_count`` read after that commit is final.
    """
    empty = [room for room in rooms if room.message_count == 0]
    if not empty:
        return
    for room in empty:
        room.summary_status = RoomSummaryStatus.DONE
        room.summary = None
        room.summary_error_code = None
        room.summary_generated_at = now
        room.transcript_deleted_at = now
        db.add(room)
    db.commit()
    for room in empty:
        db.refresh(room)


class SessionRoomRepository(BaseRepository[SessionRoom]):
    def __init__(self, session: Session):
        super().__init__(session, SessionRoom)

    def get_by_join_code(self, join_code: str) -> SessionRoom | None:
        statement = select(SessionRoom).where(col(SessionRoom.join_code) == join_code)
        return self.session.exec(statement).first()

    def get_by_access_code(self, access_code: str) -> SessionRoom | None:
        statement = select(SessionRoom).where(
            col(SessionRoom.access_code) == access_code
        )
        return self.session.exec(statement).first()

    def claim(
        self, room: SessionRoom, nonce: str, name: str | None, now: datetime
    ) -> bool:
        """Attach a device to the room if no device holds it, in one
        conditional UPDATE so two devices racing for the same room cannot
        both win. Returns False when another device got there first.

        ``name`` is the pseudonym in open mode and None in named mode (the
        preset name is kept)."""
        values: dict[str, str | datetime] = {"binding_nonce": nonce, "bound_at": now}
        if name is not None:
            values["name"] = name
        statement = (
            update(SessionRoom)
            .where(
                col(SessionRoom.id) == room.id,
                col(SessionRoom.binding_nonce).is_(None),
            )
            .values(values)
            .returning(col(SessionRoom.id))
        )
        claimed = self.session.exec(statement).scalar_one_or_none() is not None
        self.session.commit()
        self.session.refresh(room)
        return claimed

    def reset_binding(self, room: SessionRoom) -> SessionRoom:
        """Detach the current device so the next visitor can join. Keeps the
        name so the dashboard label stays stable."""
        room.binding_nonce = None
        room.bound_at = None
        self.session.add(room)
        self.session.commit()
        self.session.refresh(room)
        return room

    def set_status(
        self, room: SessionRoom, status: SessionRoomStatus, now: datetime
    ) -> SessionRoom:
        if status == SessionRoomStatus.CLOSED:
            _close_room(room, now)
        else:
            room.status = status
        self.session.add(room)
        self.session.commit()
        self.session.refresh(room)
        if status == SessionRoomStatus.CLOSED:
            _complete_empty_rooms(self.session, [room], now)
        return room

    def append_message(
        self, room_id: UUID, role: RoomMessageRole, content: str, now: datetime
    ) -> RoomMessage:
        """Store one transcript line and bump the room counters atomically.

        The sequence number comes from a single UPDATE ... RETURNING on the
        room row, so concurrent writers never collide. The update matches only
        rooms whose summary has not started; a room being purged raises
        ``TranscriptPurgedError`` instead of resurrecting its transcript.
        """
        statement = (
            update(SessionRoom)
            .where(
                col(SessionRoom.id) == room_id,
                col(SessionRoom.summary_status) == RoomSummaryStatus.NONE,
            )
            .values(
                next_seq=SessionRoom.next_seq + 1,
                message_count=SessionRoom.message_count + 1,
                last_activity_at=now,
            )
            .returning(col(SessionRoom.next_seq))
        )
        seq = self.session.exec(statement).scalar_one_or_none()
        if seq is None:
            self.session.rollback()
            raise TranscriptPurgedError(room_id)
        message = RoomMessage(
            room_id=room_id, seq=int(seq), role=role, content=content, created_at=now
        )
        self.session.add(message)
        self.session.commit()
        self.session.refresh(message)
        return message

    def add_flag(
        self,
        room: SessionRoom,
        message_id: UUID,
        category: FlagCategory,
        severity: FlagSeverity,
        detector: str,
        details: str,
        now: datetime,
    ) -> RoomFlag:
        flag = RoomFlag(
            room_id=room.id,
            message_id=message_id,
            category=category,
            severity=severity,
            detector=detector,
            details=details,
            created_at=now,
        )
        self.session.add(flag)
        self.session.flush()
        self._refresh_flag_counters(room)
        self.session.commit()
        self.session.refresh(flag)
        return flag

    def dismiss_flag(
        self, room: SessionRoom, flag: RoomFlag, now: datetime
    ) -> RoomFlag:
        flag.dismissed_at = now
        self.session.add(flag)
        self.session.flush()
        self._refresh_flag_counters(room)
        self.session.commit()
        self.session.refresh(flag)
        return flag

    def _refresh_flag_counters(self, room: SessionRoom) -> None:
        """Recompute the dashboard flag counters from the undismissed flags."""
        active = [f for f in self.list_flags(room.id) if f.dismissed_at is None]
        room.flag_count = len(active)
        room.max_flag_severity = _max_severity(active)
        self.session.add(room)

    def list_flags(self, room_id: UUID) -> list[RoomFlag]:
        statement = (
            select(RoomFlag)
            .where(col(RoomFlag.room_id) == room_id)
            .order_by(col(RoomFlag.created_at))
        )
        return list(self.session.exec(statement))

    def get_flag(self, room_id: UUID, flag_id: UUID) -> RoomFlag | None:
        statement = select(RoomFlag).where(
            col(RoomFlag.room_id) == room_id, col(RoomFlag.id) == flag_id
        )
        return self.session.exec(statement).first()

    def list_messages(
        self, room_id: UUID, after_seq: int, limit: int
    ) -> list[RoomMessage]:
        """Transcript lines with ``seq`` greater than ``after_seq``, oldest
        first. ``after_seq=0`` returns the whole transcript up to ``limit``."""
        statement = (
            select(RoomMessage)
            .where(
                col(RoomMessage.room_id) == room_id, col(RoomMessage.seq) > after_seq
            )
            .order_by(col(RoomMessage.seq))
            .limit(limit)
        )
        return list(self.session.exec(statement))

    def list_recent_messages(self, room_id: UUID, limit: int) -> list[RoomMessage]:
        """The newest ``limit`` lines in chronological order, for the LLM."""
        statement = (
            select(RoomMessage)
            .where(col(RoomMessage.room_id) == room_id)
            .order_by(col(RoomMessage.seq).desc())
            .limit(limit)
        )
        newest_first = list(self.session.exec(statement))
        return list(reversed(newest_first))

    def list_highlights(self, room_ids: list[UUID]) -> dict[UUID, RoomHighlights]:
        """Highlights of every given room, in three queries whatever the room
        count. Rooms with nothing to show map to empty highlights."""
        flags = self.session.exec(
            select(RoomFlag)
            .where(
                col(RoomFlag.room_id).in_(room_ids),
                col(RoomFlag.dismissed_at).is_(None),
            )
            .order_by(col(RoomFlag.created_at))
        )
        # ordered oldest first, so the last one written per room is the newest
        latest_flags = {flag.room_id: flag for flag in flags}

        flagged_ids = [
            f.message_id for f in latest_flags.values() if f.message_id is not None
        ]
        seq_by_message = dict(
            self.session.exec(
                select(RoomMessage.id, RoomMessage.seq).where(
                    col(RoomMessage.id).in_(flagged_ids)
                )
            ).all()
        )

        newest_seq = (
            select(
                col(RoomMessage.room_id).label("room_id"),
                func.max(RoomMessage.seq).label("seq"),
            )
            .where(
                col(RoomMessage.room_id).in_(room_ids),
                col(RoomMessage.role) == RoomMessageRole.STUDENT,
            )
            .group_by(col(RoomMessage.room_id))
            .subquery()
        )
        last_messages = {
            message.room_id: message
            for message in self.session.exec(
                select(RoomMessage).join(
                    newest_seq,
                    (col(RoomMessage.room_id) == newest_seq.c.room_id)
                    & (col(RoomMessage.seq) == newest_seq.c.seq),
                )
            )
        }

        highlights: dict[UUID, RoomHighlights] = {}
        for room_id in room_ids:
            flag = latest_flags.get(room_id)
            highlights[room_id] = RoomHighlights(
                latest_flag=flag,
                latest_flag_seq=(
                    seq_by_message.get(flag.message_id)
                    if flag is not None and flag.message_id is not None
                    else None
                ),
                last_student_message=last_messages.get(room_id),
            )
        return highlights

    def list_pending_summaries(self, limit: int) -> list[SessionRoom]:
        """Closed rooms waiting for a summary, oldest closure first."""
        statement = (
            select(SessionRoom)
            .where(col(SessionRoom.summary_status) == RoomSummaryStatus.PENDING)
            .order_by(col(SessionRoom.closed_at))
            .limit(limit)
        )
        return list(self.session.exec(statement))

    def store_summary(
        self, room: SessionRoom, summary_json: str | None, now: datetime
    ) -> SessionRoom:
        room.summary = summary_json
        room.summary_status = RoomSummaryStatus.DONE
        room.summary_error_code = None
        room.summary_generated_at = now
        self.session.add(room)
        self.session.commit()
        self.session.refresh(room)
        return room

    def record_summary_failure(
        self,
        room: SessionRoom,
        error_code: RoomSummaryErrorCode,
        max_attempts: int,
        now: datetime,
    ) -> SessionRoom:
        """Count one failed attempt. At ``max_attempts`` the room gives up and
        is marked failed with the last error code, so the transcript can be
        deleted regardless."""
        room.summary_attempts += 1
        room.summary_error_code = error_code
        if room.summary_attempts >= max_attempts:
            room.summary_status = RoomSummaryStatus.FAILED
            room.summary_generated_at = now
        self.session.add(room)
        self.session.commit()
        self.session.refresh(room)
        return room

    def delete_transcript(self, room: SessionRoom, now: datetime) -> int:
        """Delete every message of the room and stamp the deletion. Flags stay;
        their ``message_id`` becomes NULL through the FK. Returns the number
        of deleted lines."""
        flags = self.list_flags(room.id)
        for flag in flags:
            flag.message_id = None
            self.session.add(flag)
        result = self.session.exec(
            delete(RoomMessage).where(col(RoomMessage.room_id) == room.id)
        )
        room.transcript_deleted_at = now
        self.session.add(room)
        self.session.commit()
        self.session.refresh(room)
        return int(result.rowcount)


def _max_severity(flags: list[RoomFlag]) -> str | None:
    ranks = [FLAG_SEVERITY_ORDER.index(FlagSeverity(f.severity)) for f in flags]
    if not ranks:
        return None
    return FLAG_SEVERITY_ORDER[max(ranks)].value
