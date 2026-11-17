"""Tests for the chatbot branding: colour validation and image uploads.

The chat-interface branding colours must be ``#rrggbb`` hex strings so the
frontend can apply them directly as CSS values. Avatar and header logo
uploads are typed by their bytes, because they are served publicly from the
API origin: a declared image type with other bytes is refused.
"""

import io
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlmodel import Session
from starlette.datastructures import Headers

from app.api_v2.routes.chatbots.avatar import upload_chatbot_avatar
from app.api_v2.routes.chatbots.branding import upload_chatbot_header_logo
from app.api_v2.routes.chatbots.schemas import ChatbotUpdate
from app.core.rate_limit import limiter
from app.core.storage import StorageManager
from app.models.tables import User
from app.services.branding_service import BRANDING_IMAGE_MAX_BYTES
from app.services.chatbot_service import ChatbotService
from app.tests.supervised_factories import make_chatbot, make_request

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


@pytest.fixture
def stored_objects(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Stands in for the object store upload; records each stored object."""
    upload = MagicMock(return_value=True)
    monkeypatch.setattr(StorageManager, "upload_file", upload)
    monkeypatch.setattr(StorageManager, "delete_file", MagicMock(return_value=True))
    return upload


def _image_upload(data: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(data),
        filename="image.png",
        headers=Headers({"content-type": content_type}),
    )


def test_accepts_valid_hex_colors() -> None:
    update = ChatbotUpdate(accent_color="#000000")
    assert update.accent_color == "#000000"


def test_allows_none_to_reset_to_default() -> None:
    update = ChatbotUpdate(accent_color=None)
    assert update.accent_color is None


@pytest.mark.parametrize(
    "bad_value",
    ["232323", "#fff", "#12345g", "red", "#1234567"],
)
def test_rejects_non_hex_colors(bad_value: str) -> None:
    with pytest.raises(ValidationError):
        ChatbotUpdate(accent_color=bad_value)


async def test_avatar_is_stored_and_set(
    db: Session, test_user: User, stored_objects: MagicMock
) -> None:
    chatbot = make_chatbot(db, test_user)

    details = await upload_chatbot_avatar(
        make_request("POST", {}, {}),
        chatbot.id,
        _image_upload(PNG_BYTES, "image/png"),
        db,
        test_user,
        ChatbotService(db),
    )

    db.refresh(chatbot)
    assert chatbot.avatar_storage_path is not None
    assert chatbot.avatar_storage_path.endswith(".png")
    assert details.branding.avatar_url is not None
    stored_objects.assert_called_once()
    assert stored_objects.call_args.kwargs["content_type"] == "image/png"


async def test_avatar_with_png_type_but_other_bytes_is_refused(
    db: Session, test_user: User, stored_objects: MagicMock
) -> None:
    chatbot = make_chatbot(db, test_user)

    with pytest.raises(HTTPException) as exc_info:
        await upload_chatbot_avatar(
            make_request("POST", {}, {}),
            chatbot.id,
            _image_upload(b"<svg onload='alert(1)'/>", "image/png"),
            db,
            test_user,
            ChatbotService(db),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Avatar must be a PNG, JPEG, or WebP image"
    stored_objects.assert_not_called()
    db.refresh(chatbot)
    assert chatbot.avatar_storage_path is None


async def test_header_logo_over_the_size_limit_is_refused(
    db: Session, test_user: User, stored_objects: MagicMock
) -> None:
    chatbot = make_chatbot(db, test_user)
    too_large = PNG_BYTES + b"\x00" * BRANDING_IMAGE_MAX_BYTES

    with pytest.raises(HTTPException) as exc_info:
        await upload_chatbot_header_logo(
            make_request("POST", {}, {}),
            chatbot.id,
            _image_upload(too_large, "image/png"),
            db,
            test_user,
            ChatbotService(db),
        )

    assert exc_info.value.status_code == 413
    assert exc_info.value.detail == "Header logo exceeds 5 MB limit"
    stored_objects.assert_not_called()
