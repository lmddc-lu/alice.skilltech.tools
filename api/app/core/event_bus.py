"""Pub/sub fan-out for supervised-session live updates.

The API runs several uvicorn workers, so a change written by one worker (a new
room message, a flag, a status change) has to reach the SSE streams held open
by the others. Publishers send small *dirty notifications*: which session and
room changed and what kind of change it was. Subscribers never trust the
payload for content; they re-read the authoritative rows from Postgres before
emitting anything to a client. That keeps ordering trivial and makes a lost
notification harmless: the next snapshot resyncs the client.

Two implementations share the ``EventBus`` protocol: ``ValkeyEventBus`` for
docker deployments (valkey pub/sub plus TTL keys for presence) and
``InMemoryEventBus`` for tests and single-process runs. ``build_event_bus``
picks one from the URL scheme.

Client objects are created lazily on first use so a bus can be constructed at
import time and used from whichever event loop ends up running it (uvicorn's,
or the loop a scheduler thread creates with ``asyncio.run``).
"""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Protocol
from uuid import UUID

import valkey.asyncio as valkey_asyncio
from pydantic import BaseModel

from app.models.enums import SupervisedEventKind

MEMORY_SCHEME = "memory://"
VALKEY_SCHEMES = ("valkey://", "valkeys://", "redis://", "rediss://")


class BusMessage(BaseModel):
    """What changed. ``room_id`` is None for session-wide changes; ``ref_id``
    points at the message or flag row when the kind has one; ``seq`` is the
    message sequence so a subscriber can fetch only what it missed."""

    kind: SupervisedEventKind
    session_id: UUID
    room_id: UUID | None
    ref_id: UUID | None
    seq: int | None


def session_channel(session_id: UUID) -> str:
    """Channel the teacher dashboard of one session listens on."""
    return f"supervised:session:{session_id}"


def room_channel(room_id: UUID) -> str:
    """Channel the student page of one room listens on."""
    return f"supervised:room:{room_id}"


def presence_key(room_id: UUID) -> str:
    """Key whose existence means a student stream for the room is open."""
    return f"supervised:presence:{room_id}"


class Subscription(Protocol):
    async def next(self, timeout_s: float) -> BusMessage | None:
        """Wait up to ``timeout_s`` for the next message; None on timeout."""
        ...


class EventBus(Protocol):
    async def publish(self, channels: list[str], message: BusMessage) -> None: ...

    def subscribe(self, channel: str) -> AbstractAsyncContextManager[Subscription]: ...

    async def mark_present(self, room_id: UUID, ttl_s: int) -> None:
        """Record that a student stream for the room is open for ``ttl_s``."""
        ...

    async def present_rooms(self, room_ids: list[UUID]) -> set[UUID]:
        """Subset of ``room_ids`` with a live presence mark."""
        ...

    async def aclose(self) -> None: ...


class _QueueSubscription:
    def __init__(self, queue: asyncio.Queue[BusMessage]) -> None:
        self._queue = queue

    async def next(self, timeout_s: float) -> BusMessage | None:
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=timeout_s)
        except TimeoutError:
            return None


class InMemoryEventBus:
    """Single-process bus: one asyncio queue per subscriber, presence marks
    with wall-clock expiry. Used by tests and by ``memory://`` runs."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[BusMessage]]] = {}
        self._presence: dict[UUID, float] = {}

    async def publish(self, channels: list[str], message: BusMessage) -> None:
        for channel in channels:
            for queue in self._subscribers.get(channel, set()):
                queue.put_nowait(message)

    @asynccontextmanager
    async def _subscribe(self, channel: str) -> AsyncIterator[Subscription]:
        queue: asyncio.Queue[BusMessage] = asyncio.Queue()
        self._subscribers.setdefault(channel, set()).add(queue)
        try:
            yield _QueueSubscription(queue)
        finally:
            self._subscribers[channel].discard(queue)

    def subscribe(self, channel: str) -> AbstractAsyncContextManager[Subscription]:
        return self._subscribe(channel)

    async def mark_present(self, room_id: UUID, ttl_s: int) -> None:
        self._presence[room_id] = time.monotonic() + ttl_s

    async def present_rooms(self, room_ids: list[UUID]) -> set[UUID]:
        now = time.monotonic()
        return {rid for rid in room_ids if self._presence.get(rid, 0.0) > now}

    async def aclose(self) -> None:
        self._subscribers.clear()
        self._presence.clear()


class _ValkeySubscription:
    def __init__(self, pubsub: valkey_asyncio.client.PubSub) -> None:
        self._pubsub = pubsub

    async def next(self, timeout_s: float) -> BusMessage | None:
        raw = await self._pubsub.get_message(
            ignore_subscribe_messages=True, timeout=timeout_s
        )
        if raw is None:
            return None
        return BusMessage.model_validate_json(raw["data"])


class ValkeyEventBus:
    """Valkey pub/sub bus shared by all uvicorn workers.

    Pub/sub is fire-and-forget: a subscriber that is reconnecting misses the
    messages published meanwhile. SSE clients cope by resyncing from a
    snapshot on every (re)connect, so no persistence is needed and the valkey
    service can keep running without a data volume.
    """

    def __init__(self, url: str) -> None:
        self._url = url
        self._client: valkey_asyncio.Valkey | None = None

    def _connection(self) -> valkey_asyncio.Valkey:
        if self._client is None:
            self._client = valkey_asyncio.Valkey.from_url(
                self._url, decode_responses=True
            )
        return self._client

    async def publish(self, channels: list[str], message: BusMessage) -> None:
        payload = message.model_dump_json()
        client = self._connection()
        for channel in channels:
            await client.publish(channel, payload)

    @asynccontextmanager
    async def _subscribe(self, channel: str) -> AsyncIterator[Subscription]:
        pubsub = self._connection().pubsub()
        await pubsub.subscribe(channel)
        try:
            yield _ValkeySubscription(pubsub)
        finally:
            await pubsub.unsubscribe(channel)
            # PubSub.aclose is untyped in the valkey client
            await pubsub.aclose()  # type: ignore[no-untyped-call]

    def subscribe(self, channel: str) -> AbstractAsyncContextManager[Subscription]:
        return self._subscribe(channel)

    async def mark_present(self, room_id: UUID, ttl_s: int) -> None:
        await self._connection().setex(presence_key(room_id), ttl_s, "1")

    async def present_rooms(self, room_ids: list[UUID]) -> set[UUID]:
        if not room_ids:
            return set()
        values = await self._connection().mget([presence_key(rid) for rid in room_ids])
        return {
            rid
            for rid, value in zip(room_ids, values, strict=True)
            if value is not None
        }

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def build_event_bus(url: str) -> EventBus:
    """Pick the bus implementation from the URL scheme.

    :raises ValueError: for a scheme this module does not know.
    """
    if url == MEMORY_SCHEME:
        return InMemoryEventBus()
    if url.startswith(VALKEY_SCHEMES):
        return ValkeyEventBus(url)
    raise ValueError(f"EVENT_BUS_URL must be memory:// or a valkey:// URL, got {url!r}")
