"""Tests for the in-process event bus and the bus factory.

The valkey implementation is only exercised for URL selection; talking to a
real valkey is covered by the end-to-end run on the dev stack.
"""

import uuid

import pytest

from app.core.event_bus import (
    BusMessage,
    InMemoryEventBus,
    ValkeyEventBus,
    build_event_bus,
    room_channel,
    session_channel,
)
from app.models.enums import SupervisedEventKind


def _message(session_id: uuid.UUID, room_id: uuid.UUID) -> BusMessage:
    return BusMessage(
        kind=SupervisedEventKind.MESSAGE,
        session_id=session_id,
        room_id=room_id,
        ref_id=uuid.uuid4(),
        seq=3,
    )


async def test_publish_reaches_every_subscriber_of_the_channel() -> None:
    bus = InMemoryEventBus()
    session_id, room_id = uuid.uuid4(), uuid.uuid4()
    message = _message(session_id, room_id)

    async with (
        bus.subscribe(session_channel(session_id)) as teacher,
        bus.subscribe(room_channel(room_id)) as student,
        bus.subscribe(room_channel(uuid.uuid4())) as other_room,
    ):
        await bus.publish([session_channel(session_id), room_channel(room_id)], message)
        assert await teacher.next(timeout_s=0.1) == message
        assert await student.next(timeout_s=0.1) == message
        assert await other_room.next(timeout_s=0.05) is None


async def test_next_returns_none_on_timeout() -> None:
    bus = InMemoryEventBus()
    async with bus.subscribe("quiet") as sub:
        assert await sub.next(timeout_s=0.05) is None


async def test_unsubscribed_queue_no_longer_receives() -> None:
    bus = InMemoryEventBus()
    channel = session_channel(uuid.uuid4())
    async with bus.subscribe(channel):
        pass
    # publishing after the context exited must not raise or leak
    await bus.publish([channel], _message(uuid.uuid4(), uuid.uuid4()))
    async with bus.subscribe(channel) as sub:
        assert await sub.next(timeout_s=0.05) is None


async def test_presence_expires() -> None:
    bus = InMemoryEventBus()
    present, absent = uuid.uuid4(), uuid.uuid4()
    await bus.mark_present(present, ttl_s=60)
    await bus.mark_present(absent, ttl_s=0)
    assert await bus.present_rooms([present, absent]) == {present}


def test_build_event_bus_picks_implementation_from_scheme() -> None:
    assert isinstance(build_event_bus("memory://"), InMemoryEventBus)
    assert isinstance(build_event_bus("valkey://valkey:6379/1"), ValkeyEventBus)


def test_build_event_bus_rejects_unknown_scheme() -> None:
    with pytest.raises(ValueError, match="EVENT_BUS_URL"):
        build_event_bus("amqp://localhost/")
