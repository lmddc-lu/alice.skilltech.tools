"""Storing a chatbot's avatar and header logo.

Images are typed by their first bytes, not by a declared content type,
because they are served publicly from the API origin. GIFs are refused so
the chat UI shows no animation; SVGs are refused because an SVG opened
from the API origin can run scripts.
"""

import logging
import os
import tempfile
from collections.abc import Callable
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlmodel import Session

from app.core.storage import (
    StorageManager,
    get_chatbot_avatar_path,
    get_chatbot_header_logo_path,
)
from app.models.tables import Chatbot
from app.repositories.chatbot import ChatbotRepository

logger = logging.getLogger(__name__)

BRANDING_IMAGE_MAX_BYTES = 5 * 1024 * 1024

_WEBP_RIFF = b"RIFF"
_WEBP_TAG = b"WEBP"


class InvalidImageError(Exception):
    """The bytes are empty or not a PNG, JPEG or WebP image."""


class ImageTooLargeError(Exception):
    """The image is over BRANDING_IMAGE_MAX_BYTES."""


def detect_image_type(data: bytes) -> tuple[str, str] | None:
    """``(extension, content type)`` of a PNG, JPEG or WebP image, read from
    its first bytes, or None for anything else."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if data[:4] == _WEBP_RIFF and data[8:12] == _WEBP_TAG:
        return ".webp", "image/webp"
    return None


def check_branding_image(data: bytes, label: str) -> tuple[str, str]:
    """``(extension, content type)`` of an image allowed as branding.

    ``label`` names the image in the error messages ("Avatar").
    """
    if not data:
        raise InvalidImageError("Uploaded file is empty")
    image_type = detect_image_type(data)
    if image_type is None:
        raise InvalidImageError(f"{label} must be a PNG, JPEG, or WebP image")
    if len(data) > BRANDING_IMAGE_MAX_BYTES:
        raise ImageTooLargeError(
            f"{label} exceeds {BRANDING_IMAGE_MAX_BYTES // (1024 * 1024)} MB limit"
        )
    return image_type


class BrandingService:
    """Stores branding images and points the chatbot's columns at them."""

    def __init__(self, session: Session) -> None:
        self.chatbot_repo = ChatbotRepository(session)
        self.storage = StorageManager()

    def store_avatar(self, chatbot: Chatbot, data: bytes) -> str:
        """Store a new avatar, set ``avatar_storage_path`` and return it."""
        storage_path = self._store_object(
            chatbot, data, "Avatar", get_chatbot_avatar_path
        )
        previous_path = chatbot.avatar_storage_path
        self.chatbot_repo.update_chatbot(
            chatbot_id=chatbot.id,
            chatbot_in={"avatar_storage_path": storage_path},
        )
        self._delete_previous(previous_path, storage_path)
        return storage_path

    def store_header_logo(self, chatbot: Chatbot, data: bytes) -> str:
        """Store a new header logo, set ``header_logo_storage_path`` and
        return it."""
        storage_path = self._store_object(
            chatbot, data, "Header logo", get_chatbot_header_logo_path
        )
        previous_path = chatbot.header_logo_storage_path
        self.chatbot_repo.update_chatbot(
            chatbot_id=chatbot.id,
            chatbot_in={"header_logo_storage_path": storage_path},
        )
        self._delete_previous(previous_path, storage_path)
        return storage_path

    def _store_object(
        self,
        chatbot: Chatbot,
        data: bytes,
        label: str,
        build_path: Callable[[UUID, UUID, str], str],
    ) -> str:
        """Check the image and upload it under a fresh name."""
        extension, content_type = check_branding_image(data, label)
        storage_path = build_path(
            chatbot.owner_id, chatbot.id, f"{uuid4().hex}{extension}"
        )

        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=extension)
        try:
            tmp.write(data)
            tmp.close()
            uploaded = self.storage.upload_file(
                local_path=tmp.name,
                storage_path=storage_path,
                content_type=content_type,
            )
            if not uploaded:
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to store {label.lower()} image",
                )
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
        return storage_path

    def _delete_previous(self, previous_path: str | None, storage_path: str) -> None:
        """Best-effort cleanup: the new image is already active."""
        if not previous_path or previous_path == storage_path:
            return
        try:
            self.storage.delete_file(previous_path)
        except Exception as e:
            logger.warning(
                "Failed to delete previous branding image",
                extra={"storage_path": previous_path, "error": str(e)},
            )
