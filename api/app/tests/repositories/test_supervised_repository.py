"""Tests for the supervised session and room repositories on SQLite."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session, select

from app.models.enums import (
    FlagCategory,
    FlagSeverity,
    InterfaceLanguage,
    RoomMessageRole,
    RoomSummaryErrorCode,
    RoomSummaryStatus,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedSessionStatus,
)
from app.models.tables import RoomMessage, SessionRoom, SupervisedSession, User
from app.repositories.supervised import (
    SessionRoomRepository,
    SupervisedSessionRepository,
    TranscriptPurgedError,
)

NOW = datetime(2026, 9, 7, 14, 0, tzinfo=UTC)


def _session_row(owner: User, ends_in: timedelta) -> SupervisedSession:
    return SupervisedSession(
        owner_id=owner.id,
        chatbot_id=None,
        chatbot_name="Histoire",
        title="3eB mardi",
        identification_mode=SessionIdentificationMode.NAMED,
        language=InterfaceLanguage.FR,
        created_at=NOW,
        ends_at=NOW + ends_in,
    )


def _rooms(session_id: uuid.UUID, count: int) -> list[SessionRoom]:
    return [
        SessionRoom(
            session_id=session_id,
            position=i + 1,
            name=f"Groupe {i + 1}",
            join_code=f"code{i:06d}",
        )
        for i in range(count)
    ]


@pytest.fixture
def repos(db: Session) -> tuple[SupervisedSessionRepository, SessionRoomRepository]:
    return SupervisedSessionRepository(db), SessionRoomRepository(db)


@pytest.fixture
def live_session(
    test_user: User,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> SupervisedSession:
    sessions, _ = repos
    row = _session_row(test_user, timedelta(hours=1))
    return sessions.create_with_rooms(row, _rooms(row.id, 3))


def test_create_with_rooms_links_rooms_in_order(
    live_session: SupervisedSession,
) -> None:
    assert [r.position for r in live_session.rooms] == [1, 2, 3]
    assert all(r.session_id == live_session.id for r in live_session.rooms)
    assert all(r.status == SessionRoomStatus.OPEN for r in live_session.rooms)


def test_append_message_numbers_sequentially_and_counts(
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    _, rooms = repos
    room = live_session.rooms[0]
    first = rooms.append_message(room.id, RoomMessageRole.STUDENT, "bonjour", NOW)
    second = rooms.append_message(
        room.id, RoomMessageRole.ASSISTANT, "bonjour !", NOW + timedelta(seconds=2)
    )
    rooms.session.refresh(room)

    assert (first.seq, second.seq) == (1, 2)
    assert room.message_count == 2
    assert room.next_seq == 2
    assert room.last_activity_at == NOW + timedelta(seconds=2)


def test_append_message_refuses_once_summary_started(
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    _, rooms = repos
    room = live_session.rooms[0]
    rooms.append_message(room.id, RoomMessageRole.STUDENT, "hello", NOW)
    rooms.set_status(room, SessionRoomStatus.CLOSED, NOW)
    assert room.summary_status == RoomSummaryStatus.PENDING

    with pytest.raises(TranscriptPurgedError):
        rooms.append_message(room.id, RoomMessageRole.ASSISTANT, "late", NOW)


def test_flags_drive_room_counters(
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    _, rooms = repos
    room = live_session.rooms[1]
    msg = rooms.append_message(room.id, RoomMessageRole.STUDENT, "[EMAIL_1]", NOW)
    low = rooms.add_flag(
        room,
        msg.id,
        FlagCategory.PERSONAL_DATA,
        FlagSeverity.LOW,
        "pii-filter",
        "[]",
        NOW,
    )
    rooms.add_flag(
        room,
        msg.id,
        FlagCategory.PERSONAL_DATA,
        FlagSeverity.HIGH,
        "pii-filter",
        "[]",
        NOW,
    )
    assert (room.flag_count, room.max_flag_severity) == (2, FlagSeverity.HIGH)

    high = [f for f in rooms.list_flags(room.id) if f.severity == FlagSeverity.HIGH][0]
    rooms.dismiss_flag(room, high, NOW)
    assert (room.flag_count, room.max_flag_severity) == (1, FlagSeverity.LOW)

    rooms.dismiss_flag(room, low, NOW)
    assert (room.flag_count, room.max_flag_severity) == (0, None)


def test_delete_transcript_keeps_flags_without_message_link(
    db: Session,
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    _, rooms = repos
    room = live_session.rooms[2]
    msg = rooms.append_message(room.id, RoomMessageRole.STUDENT, "[IBAN_1]", NOW)
    rooms.add_flag(
        room,
        msg.id,
        FlagCategory.PERSONAL_DATA,
        FlagSeverity.HIGH,
        "pii-filter",
        "[]",
        NOW,
    )

    deleted = rooms.delete_transcript(room, NOW)

    assert deleted == 1
    assert db.exec(select(RoomMessage)).all() == []
    flags = rooms.list_flags(room.id)
    assert len(flags) == 1 and flags[0].message_id is None
    assert room.transcript_deleted_at is not None


def test_list_messages_after_seq_and_recent_window(
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    _, rooms = repos
    room = live_session.rooms[0]
    for i in range(5):
        rooms.append_message(room.id, RoomMessageRole.STUDENT, f"m{i}", NOW)

    assert [m.content for m in rooms.list_messages(room.id, 3, 100)] == ["m3", "m4"]
    assert [m.content for m in rooms.list_recent_messages(room.id, 2)] == ["m3", "m4"]


def test_mark_ended_closes_open_rooms_and_completes_empty_ones(
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    sessions, rooms = repos
    already_closed, busy, empty = live_session.rooms
    rooms.append_message(already_closed.id, RoomMessageRole.STUDENT, "hi", NOW)
    rooms.set_status(
        already_closed, SessionRoomStatus.CLOSED, NOW - timedelta(minutes=5)
    )
    rooms.append_message(busy.id, RoomMessageRole.STUDENT, "hello", NOW)

    changed = sessions.mark_ended(live_session, NOW)

    assert live_session.status == SupervisedSessionStatus.ENDED
    assert live_session.ended_at is not None
    assert {r.position for r in changed} == {2, 3}
    assert all(r.status == SessionRoomStatus.CLOSED for r in live_session.rooms)
    assert busy.summary_status == RoomSummaryStatus.PENDING
    # no message: nothing to summarise, so no wait for the sweep
    assert empty.summary_status == RoomSummaryStatus.DONE
    assert empty.summary is None
    assert empty.transcript_deleted_at is not None


def test_list_expired_active_and_pending_summaries(
    test_user: User,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    sessions, rooms = repos
    expired_row = _session_row(test_user, timedelta(minutes=-1))
    expired = sessions.create_with_rooms(expired_row, _rooms(expired_row.id, 1))
    sessions.create_with_rooms(_session_row(test_user, timedelta(hours=1)), [])

    assert [s.id for s in sessions.list_expired_active(NOW)] == [expired.id]

    room = expired.rooms[0]
    rooms.append_message(room.id, RoomMessageRole.STUDENT, "hello", NOW)
    assert rooms.list_pending_summaries(10) == []
    rooms.set_status(room, SessionRoomStatus.CLOSED, NOW)
    # due on the next sweep, no delay after closing
    assert [r.id for r in rooms.list_pending_summaries(10)] == [room.id]


def test_summary_failure_gives_up_at_max_attempts(
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    _, rooms = repos
    room = live_session.rooms[0]
    rooms.append_message(room.id, RoomMessageRole.STUDENT, "hello", NOW)
    rooms.set_status(room, SessionRoomStatus.CLOSED, NOW)

    rooms.record_summary_failure(room, RoomSummaryErrorCode.LLM_TIMEOUT, 2, NOW)
    assert room.summary_status == RoomSummaryStatus.PENDING
    rooms.record_summary_failure(room, RoomSummaryErrorCode.LLM_UNAVAILABLE, 2, NOW)
    assert room.summary_status == RoomSummaryStatus.FAILED
    assert room.summary_error_code == RoomSummaryErrorCode.LLM_UNAVAILABLE
    assert room.summary_attempts == 2


def test_claim_and_reset_binding(
    live_session: SupervisedSession,
    repos: tuple[SupervisedSessionRepository, SessionRoomRepository],
) -> None:
    _, rooms = repos
    room = live_session.rooms[0]
    assert rooms.claim(room, "nonce-1", "Léa W.", NOW)
    assert (room.binding_nonce, room.name) == ("nonce-1", "Léa W.")

    # a second device cannot take a room that is held
    assert not rooms.claim(room, "nonce-2", "Tom", NOW)
    assert (room.binding_nonce, room.name) == ("nonce-1", "Léa W.")

    rooms.reset_binding(room)
    assert room.binding_nonce is None and room.bound_at is None
    assert room.name == "Léa W."
