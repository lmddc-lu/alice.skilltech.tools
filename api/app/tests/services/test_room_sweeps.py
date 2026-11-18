"""Tests for the scheduler sweeps over supervised sessions."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session

from app.core.event_bus import InMemoryEventBus, session_channel
from app.models.enums import (
    InterfaceLanguage,
    RoomMessageRole,
    RoomSummaryErrorCode,
    RoomSummaryStatus,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedEventKind,
    SupervisedSessionStatus,
)
from app.models.tables import User
from app.repositories.supervised import SessionRoomRepository
from app.services import room_sweeps
from app.services.room_sweeps import end_expired_sessions, process_pending_summaries
from app.services.summary_service import (
    RoomSummary,
    SummaryGenerationError,
    parse_room_summary,
)
from app.tests.supervised_factories import make_chatbot, make_session


async def test_end_expired_sessions_is_idempotent_and_publishes(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    expired = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(minutes=-2),
    )
    SessionRoomRepository(db).append_message(
        expired.rooms[0].id, RoomMessageRole.STUDENT, "hello", datetime.now(UTC)
    )
    make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["B"],
        timedelta(hours=1),
    )
    bus = InMemoryEventBus()
    async with bus.subscribe(session_channel(expired.id)) as sub:
        assert await end_expired_sessions(db, datetime.now(UTC), bus) == 1
        kinds = [(await sub.next(0.05)).kind for _ in range(2)]  # type: ignore[union-attr]
    assert kinds == [SupervisedEventKind.ROOM, SupervisedEventKind.SESSION]
    assert expired.status == SupervisedSessionStatus.ENDED
    assert expired.rooms[0].summary_status == RoomSummaryStatus.PENDING
    assert await end_expired_sessions(db, datetime.now(UTC), bus) == 0


async def test_summaries_are_stored_and_transcripts_deleted(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["Groupe 3", "Empty", "Silent"],
        timedelta(hours=1),
    )
    repo = SessionRoomRepository(db)
    busy, empty, silent = session_row.rooms
    # the student never wrote: only the opening question and a teacher note
    repo.append_message(
        silent.id,
        RoomMessageRole.ASSISTANT,
        "Sur quoi travailles-tu ?",
        datetime.now(UTC),
    )
    repo.append_message(
        silent.id, RoomMessageRole.TEACHER, "Tu es là ?", datetime.now(UTC)
    )
    repo.append_message(
        busy.id, RoomMessageRole.STUDENT, "Vienne 1815 ?", datetime.now(UTC)
    )
    repo.append_message(
        busy.id, RoomMessageRole.ASSISTANT, "Le congrès...", datetime.now(UTC)
    )
    closed_at = datetime.now(UTC) - timedelta(minutes=5)
    repo.set_status(busy, SessionRoomStatus.CLOSED, closed_at)
    repo.set_status(empty, SessionRoomStatus.CLOSED, closed_at)
    repo.set_status(silent, SessionRoomStatus.CLOSED, closed_at)
    # the empty room is completed on close, without the sweep
    assert empty.summary_status == RoomSummaryStatus.DONE

    calls: list[tuple[str, InterfaceLanguage, str, str]] = []
    summary = RoomSummary(
        questions=["Vienna"], topics=[], difficulties=[], flagged=[], follow_up=[]
    )

    async def fake_summarize(
        transcript: str, language: InterfaceLanguage, label: str, flags: str
    ) -> RoomSummary:
        calls.append((transcript, language, label, flags))
        return summary

    monkeypatch.setattr(room_sweeps, "summarize_transcript", fake_summarize)

    result = await process_pending_summaries(
        db, datetime.now(UTC), InMemoryEventBus(), 3, 10
    )

    assert (result.done, result.failed, result.retried) == (2, 0, 0)
    assert calls == [
        (
            "Student: Vienne 1815 ?\nAssistant: Le congrès...",
            InterfaceLanguage.FR,
            "Groupe 3",
            "No content was flagged in this conversation.",
        )
    ]
    assert busy.summary_status == RoomSummaryStatus.DONE
    assert busy.summary is not None and parse_room_summary(busy.summary) == summary
    assert busy.transcript_deleted_at is not None
    assert repo.list_messages(busy.id, 0, 10) == []
    assert empty.summary_status == RoomSummaryStatus.DONE and empty.summary is None
    # no LLM call for the silent room, and its transcript is purged too
    assert silent.summary_status == RoomSummaryStatus.DONE
    assert silent.summary is None and silent.transcript_deleted_at is not None


async def test_failures_retry_then_give_up_but_still_delete(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(hours=1),
    )
    repo = SessionRoomRepository(db)
    room = session_row.rooms[0]
    repo.append_message(room.id, RoomMessageRole.STUDENT, "hello", datetime.now(UTC))
    repo.set_status(
        room, SessionRoomStatus.CLOSED, datetime.now(UTC) - timedelta(minutes=5)
    )

    async def failing(
        _transcript: str, _language: InterfaceLanguage, _label: str, _flags: str
    ) -> str:
        raise SummaryGenerationError(RoomSummaryErrorCode.LLM_TIMEOUT, "slow")

    monkeypatch.setattr(room_sweeps, "summarize_transcript", failing)
    bus = InMemoryEventBus()

    first = await process_pending_summaries(db, datetime.now(UTC), bus, 2, 10)
    assert (first.retried, first.failed) == (1, 0)
    assert room.summary_status == RoomSummaryStatus.PENDING
    assert repo.list_messages(room.id, 0, 10) != []

    second = await process_pending_summaries(db, datetime.now(UTC), bus, 2, 10)
    assert (second.retried, second.failed) == (0, 1)
    assert room.summary_status == RoomSummaryStatus.FAILED
    assert room.summary_error_code == RoomSummaryErrorCode.LLM_TIMEOUT
    assert repo.list_messages(room.id, 0, 10) == []
    assert room.transcript_deleted_at is not None
