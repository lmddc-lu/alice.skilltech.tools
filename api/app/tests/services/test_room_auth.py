"""Tests for the room credential (JWT in a cookie named after the room)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Response

from app.models.enums import RoomAccessErrorCode
from app.models.tables import SessionRoom
from app.services.room_auth import (
    issue_room_token,
    room_cookie_name,
    room_cookie_path,
    set_room_cookie,
    verify_room_token,
)
from app.services.supervised_service import RoomAccessError
from app.utils.auth import create_access_token

NOW = datetime.now(UTC)
LATER = NOW + timedelta(hours=2)


def _room(nonce: str | None) -> SessionRoom:
    return SessionRoom(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        position=1,
        join_code="abcdefghjk",
        binding_nonce=nonce,
    )


def test_round_trip() -> None:
    room = _room("nonce-1")
    token = issue_room_token(room.id, "nonce-1", NOW, LATER)
    verify_room_token(token, room)


@pytest.mark.parametrize(
    "token_for",
    ["missing", "other_room", "old_nonce", "teacher_token", "garbage"],
)
def test_rejections(token_for: str) -> None:
    room = _room("nonce-2")
    tokens = {
        "missing": None,
        "other_room": issue_room_token(uuid.uuid4(), "nonce-2", NOW, LATER),
        "old_nonce": issue_room_token(room.id, "nonce-1", NOW, LATER),
        "teacher_token": create_access_token(str(uuid.uuid4())),
        "garbage": "not-a-jwt",
    }
    with pytest.raises(RoomAccessError) as exc:
        verify_room_token(tokens[token_for], room)
    assert exc.value.code == RoomAccessErrorCode.ROOM_ACCESS_REVOKED
    assert exc.value.http_status == 403


def test_unbound_room_rejects_every_token() -> None:
    room = _room(None)
    token = issue_room_token(room.id, "nonce-1", NOW, LATER)
    with pytest.raises(RoomAccessError):
        verify_room_token(token, room)


def test_cookie_is_httponly_named_after_the_room_and_scoped_to_rooms() -> None:
    response = Response()
    path = room_cookie_path("/api/v2")
    set_room_cookie(response, "abcdefghjk", "tok", LATER, path, secure=True)
    header = response.headers["set-cookie"]

    assert header.startswith(f"{room_cookie_name('abcdefghjk')}=tok")
    assert "HttpOnly" in header and "Secure" in header
    assert "Path=/api/v2/rooms;" in header
    assert "SameSite=lax" in header
