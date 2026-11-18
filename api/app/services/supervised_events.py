"""Where supervised-session changes are announced on the event bus.

Room-level changes go to both the session channel (teacher dashboard) and the
room channel (the student's page); session-level changes only to the session
channel. Payloads are notifications, the SSE handlers re-read the rows.
"""

from uuid import UUID

from app.core.event_bus import BusMessage, EventBus, room_channel, session_channel
from app.models.enums import SupervisedEventKind


async def publish_room_event(
    bus: EventBus,
    kind: SupervisedEventKind,
    session_id: UUID,
    room_id: UUID,
    ref_id: UUID | None,
    seq: int | None,
) -> None:
    await bus.publish(
        [session_channel(session_id), room_channel(room_id)],
        BusMessage(
            kind=kind, session_id=session_id, room_id=room_id, ref_id=ref_id, seq=seq
        ),
    )


async def publish_session_event(
    bus: EventBus, kind: SupervisedEventKind, session_id: UUID
) -> None:
    await bus.publish(
        [session_channel(session_id)],
        BusMessage(
            kind=kind, session_id=session_id, room_id=None, ref_id=None, seq=None
        ),
    )
