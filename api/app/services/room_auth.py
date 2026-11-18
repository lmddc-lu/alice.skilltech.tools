"""The credential a student device holds for one room.

Joining a room mints a JWT of type ``room`` carrying the room id and the
room's current ``binding_nonce``. It travels in an HttpOnly cookie named after
the room, so a device can hold several rooms without them clashing. Every
room cookie is scoped to the rooms API path: ``fetch`` and ``EventSource``
send it to the room's own endpoints, and the join page, which resolves an
access code to a room, can tell that this browser already holds it. The
teacher's ``reset-access`` clears the nonce, which invalidates every cookie
issued before it while the access code keeps working.

This module never reads or clears the teacher ``token`` cookie.
"""

from datetime import datetime
from uuid import UUID

from fastapi import Response

from app.models.enums import RoomAccessErrorCode
from app.models.tables import SessionRoom
from app.services.supervised_service import RoomAccessError
from app.utils.auth import create_token, decode_token

ROOM_TOKEN_TYPE = "room"


def room_cookie_name(join_code: str) -> str:
    return f"room_{join_code}"


def room_cookie_path(api_prefix: str) -> str:
    return f"{api_prefix}/rooms"


def issue_room_token(
    room_id: UUID, binding_nonce: str, now: datetime, expires_at: datetime
) -> str:
    return create_token(
        data={"type": ROOM_TOKEN_TYPE, "room_id": str(room_id), "nonce": binding_nonce},
        expires_delta=expires_at - now,
    )


def verify_room_token(token: str | None, room: SessionRoom) -> None:
    """Accept only a room token for this room carrying its current nonce.

    :raises RoomAccessError: ``room_access_revoked`` (403) for a missing,
        expired, foreign or superseded token.
    """
    if token is None:
        raise RoomAccessError(RoomAccessErrorCode.ROOM_ACCESS_REVOKED, 403)
    data = decode_token(token)
    if (
        data is None
        or data.get("type") != ROOM_TOKEN_TYPE
        or data.get("room_id") != str(room.id)
        or room.binding_nonce is None
        or data.get("nonce") != room.binding_nonce
    ):
        raise RoomAccessError(RoomAccessErrorCode.ROOM_ACCESS_REVOKED, 403)


def set_room_cookie(
    response: Response,
    join_code: str,
    token: str,
    expires_at: datetime,
    path: str,
    secure: bool,
) -> None:
    response.set_cookie(
        key=room_cookie_name(join_code),
        value=token,
        expires=expires_at,
        httponly=True,
        secure=secure,
        samesite="lax",
        path=path,
    )
