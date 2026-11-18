"""Tests for the SSE generators behind the supervised event streams."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.api_v2.routes.supervised import events
from app.api_v2.routes.supervised.events import (
    student_event_stream,
    teacher_event_stream,
)
from app.core.config import settings
from app.core.event_bus import InMemoryEventBus
from app.models.enums import (
    RoomMessageRole,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedEventKind,
)
from app.models.tables import SupervisedSession, User
from app.repositories.supervised import SessionRoomRepository
from app.services.supervised_events import publish_room_event
from app.tests.supervised_factories import make_chatbot, make_session


@pytest.fixture(autouse=True)
def _fast_heartbeat(monkeypatch: pytest.MonkeyPatch, test_engine: Engine) -> None:
    monkeypatch.setattr(settings, "SUPERVISED_SSE_HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(events, "engine", test_engine)


@pytest.fixture
def live(db: Session, test_user: User) -> SupervisedSession:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(hours=1),
    )
    SessionRoomRepository(db).claim(
        session_row.rooms[0], "nonce", None, datetime.now(UTC)
    )
    return session_row


def _parse(frame: bytes) -> tuple[str, dict]:  # type: ignore[type-arg]
    event_line, data_line, _ = frame.decode().split("\n", 2)
    return event_line.removeprefix("event: "), json.loads(
        data_line.removeprefix("data: ")
    )


async def _take(gen: AsyncIterator[bytes], count: int) -> list[tuple[str, dict]]:  # type: ignore[type-arg]
    frames: list[tuple[str, dict]] = []  # type: ignore[type-arg]
    async for frame in gen:
        frames.append(_parse(frame))
        if len(frames) == count:
            break
    return frames


async def test_teacher_stream_sends_snapshot_heartbeat_then_events(
    db: Session, live: SupervisedSession
) -> None:
    bus = InMemoryEventBus()
    room = live.rooms[0]
    gen = teacher_event_stream(live.id, bus)

    first = await _take(gen, 2)
    assert first[0][0] == "snapshot"
    assert first[0][1]["session"]["rooms"][0]["name"] == "A"
    assert first[1][0] == "heartbeat"

    message = SessionRoomRepository(db).append_message(
        room.id, RoomMessageRole.STUDENT, "[EMAIL_1]?", datetime.now(UTC)
    )
    await publish_room_event(
        bus, SupervisedEventKind.MESSAGE, live.id, room.id, message.id, message.seq
    )
    await publish_room_event(
        bus, SupervisedEventKind.ROOM, live.id, room.id, None, None
    )

    frames = await _take(gen, 2)
    assert (
        frames[0][0] == "message" and frames[0][1]["message"]["content"] == "[EMAIL_1]?"
    )
    assert frames[1][0] == "room" and frames[1][1]["message_count"] == 1
    await gen.aclose()


async def test_teacher_stream_keeps_a_change_made_while_it_connects(
    monkeypatch: pytest.MonkeyPatch, live: SupervisedSession
) -> None:
    """A change published while the snapshot is being read still reaches the
    dashboard, so a reconnect always ends in the current state."""
    bus = InMemoryEventBus()
    room = live.rooms[0]
    read_snapshot = events._teacher_snapshot

    async def snapshot_with_a_change_in_between(
        session_id: object, bus_arg: InMemoryEventBus
    ) -> bytes | None:
        await publish_room_event(
            bus, SupervisedEventKind.ROOM, live.id, room.id, None, None
        )
        return await read_snapshot(session_id, bus_arg)  # type: ignore[arg-type]

    monkeypatch.setattr(events, "_teacher_snapshot", snapshot_with_a_change_in_between)
    frames = await _take(teacher_event_stream(live.id, bus), 2)
    assert [name for name, _ in frames] == ["snapshot", "room"]


async def test_student_stream_stops_on_access_revoked_and_on_close(
    db: Session, live: SupervisedSession
) -> None:
    room = live.rooms[0]
    bus = InMemoryEventBus()

    # The first heartbeat proves the generator has subscribed; a message
    # published before that would be lost, as on the real bus.
    gen = student_event_stream(room.id, bus)
    first = await _take(gen, 2)
    assert first[0][0] == "snapshot" and first[0][1]["room"]["status"] == "open"
    assert first[1][0] == "heartbeat"
    await publish_room_event(
        bus, SupervisedEventKind.ACCESS_REVOKED, live.id, room.id, None, None
    )
    rest = [_parse(f) async for f in gen]
    assert [name for name, _ in rest] == ["access_revoked"]

    gen = student_event_stream(room.id, bus)
    await _take(gen, 2)
    SessionRoomRepository(db).set_status(
        room, SessionRoomStatus.CLOSED, datetime.now(UTC)
    )
    await publish_room_event(
        bus, SupervisedEventKind.ROOM, live.id, room.id, None, None
    )
    rest = [_parse(f) async for f in gen]
    assert rest[-1][0] == "room" and rest[-1][1]["status"] == "closed"

    # a stream opened on an already closed room ends after the snapshot
    frames = [_parse(f) async for f in student_event_stream(room.id, bus)]
    assert [name for name, _ in frames] == ["snapshot"]


async def test_student_stream_heartbeats_keep_presence(live: SupervisedSession) -> None:
    room = live.rooms[0]
    bus = InMemoryEventBus()
    gen = student_event_stream(room.id, bus)
    frames = await _take(gen, 3)
    assert [name for name, _ in frames] == ["snapshot", "heartbeat", "heartbeat"]
    assert await bus.present_rooms([room.id]) == {room.id}
    await gen.aclose()
    await asyncio.sleep(0)
