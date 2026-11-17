"""Chatbot header-logo upload / retrieval / removal endpoints.

The header logo replaces the default product logo in the top-left of the
chat interface. Uploading and removing it is reserved for the chatbot owner;
serving it is public so the embedded/public chat can render it.
"""

import logging
import mimetypes
from uuid import UUID

from fastapi import File, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from app.api_v2.deps import ChatbotServiceDep, SessionDep, UserDep
from app.core.rate_limit import limiter
from app.core.storage import StorageManager
from app.models.schemas import DetailedChatbotResponse
from app.repositories.chatbot import ChatbotRepository
from app.services.access_service import AccessService
from app.services.branding_service import (
    BrandingService,
    ImageTooLargeError,
    InvalidImageError,
)

from .router import router

logger = logging.getLogger(__name__)


@router.post("/chatbots/{chatbot_id}/header-logo")
@limiter.limit("10/minute")
async def upload_chatbot_header_logo(
    request: Request,
    chatbot_id: UUID,
    file: UploadFile = File(...),
    session: SessionDep = None,  # type: ignore[assignment]
    user: UserDep = None,  # type: ignore[assignment]
    chatbot_service: ChatbotServiceDep = None,  # type: ignore[assignment]
) -> DetailedChatbotResponse:
    """Upload a custom header logo for a chatbot.

    Overwrites any previous logo. The old object is deleted only after the
    new one is stored, so the chatbot is never left without a logo if the
    upload succeeds.
    """
    chatbot_repo = ChatbotRepository(session)
    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    AccessService.verify_ownership(chatbot, user)

    content = await file.read()
    try:
        BrandingService(session).store_header_logo(chatbot, content)
    except InvalidImageError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ImageTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e))

    return chatbot_service.build_detailed_response(chatbot)


@router.delete("/chatbots/{chatbot_id}/header-logo")
def delete_chatbot_header_logo(
    chatbot_id: UUID,
    session: SessionDep,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> DetailedChatbotResponse:
    """Remove a chatbot's custom header logo."""
    chatbot_repo = ChatbotRepository(session)
    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    AccessService.verify_ownership(chatbot, user)

    previous_path = chatbot.header_logo_storage_path
    updated_chatbot = chatbot_repo.update_chatbot(
        chatbot_id=chatbot_id,
        chatbot_in={"header_logo_storage_path": None},
    )

    if previous_path:
        try:
            StorageManager().delete_file(previous_path)
        except Exception as e:
            logger.warning(f"Failed to delete header logo {previous_path}: {e}")

    return chatbot_service.build_detailed_response(updated_chatbot)


@router.get("/chatbots/{chatbot_id}/header-logo")
def get_chatbot_header_logo(
    chatbot_id: UUID,
    session: SessionDep,
    v: str | None = Query(default=None),
) -> StreamingResponse:
    """Stream a chatbot's custom header logo through the API.

    ``v`` is ignored on the server. It's a cache-busting query param driven
    off the stored filename, so replacing the logo forces a fresh fetch.
    """
    chatbot_repo = ChatbotRepository(session)
    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot or not chatbot.header_logo_storage_path:
        raise HTTPException(status_code=404, detail="Header logo not found")

    storage_path = chatbot.header_logo_storage_path
    mime_type, _ = mimetypes.guess_type(storage_path)
    if not mime_type:
        mime_type = "application/octet-stream"

    storage = StorageManager()
    try:
        response = storage.client.get_object(
            bucket_name=storage.bucket_name,
            object_name=storage_path,
        )
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve header logo")

    # URL carries a hash of the stored filename, so any new upload produces
    # a new URL. safe to cache aggressively.
    return StreamingResponse(
        response.stream(),
        media_type=mime_type,
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )
