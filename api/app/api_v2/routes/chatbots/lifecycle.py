"""Per-chatbot lifecycle endpoints: partial update, token rotation, delete."""

import json
import logging
import uuid
from uuid import UUID

from fastapi import HTTPException

from app.api_v2.deps import (
    ChatbotServiceDep,
    KnowledgebaseServiceDep,
    SessionDep,
    UserDep,
)
from app.core.storage import StorageManager
from app.models.enums import KnowledgeBaseStatus
from app.models.schemas import DetailedChatbotResponse
from app.repositories.chatbot import ChatbotRepository
from app.services.access_service import AccessService
from app.services.scheduler_service import scheduler_service

from .router import router
from .schemas import ChatbotUpdate


@router.patch("/chatbots/{chatbot_id}")
def update_chatbot(
    chatbot_id: UUID,
    chatbot_data: ChatbotUpdate,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> DetailedChatbotResponse:
    """Update a chatbot's metadata (name, description, persona)."""
    chatbot_repo = ChatbotRepository(chatbot_service.session)

    existing_chatbot = chatbot_repo.get(chatbot_id)
    if not existing_chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(existing_chatbot, user)

    update_data = chatbot_data.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="No fields provided for update")

    if "password" in update_data and update_data["password"]:
        update_data["password_hash"] = AccessService.hash_password(
            update_data.pop("password")
        )
    elif "password" in update_data:
        update_data.pop("password")

    access_level = update_data.get("access_level", existing_chatbot.access_level)
    password_hash = update_data.get("password_hash", existing_chatbot.password_hash)
    if access_level == ChatbotAccessLevel.PASSWORD and not password_hash:
        raise HTTPException(
            status_code=400,
            detail="Access level 'password' requires a password",
        )

    if update_data.get("prompt_suggestions") is not None:
        update_data["prompt_suggestions"] = dump_prompt_suggestions(
            update_data["prompt_suggestions"]
        )
    if update_data.get("opening_question") is not None:
        update_data["opening_question"] = dump_opening_question(
            update_data["opening_question"]
        )

    updated_chatbot = chatbot_repo.update_chatbot(
        chatbot_id=chatbot_id, chatbot_in=update_data
    )

    return chatbot_service.build_detailed_response(updated_chatbot)


@router.post("/chatbots/{chatbot_id}/rotate-token")
def rotate_chatbot_token(
    chatbot_id: UUID,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> DetailedChatbotResponse:
    """Generate a fresh API token for a chatbot, invalidating the previous one."""
    chatbot_repo = ChatbotRepository(chatbot_service.session)

    existing_chatbot = chatbot_repo.get(chatbot_id)
    if not existing_chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(existing_chatbot, user)

    new_token = str(uuid.uuid4()).replace("-", "")
    updated_chatbot = chatbot_repo.update_chatbot(
        chatbot_id=chatbot_id, chatbot_in={"token": new_token}
    )

    return chatbot_service.build_detailed_response(updated_chatbot)


@router.delete("/chatbots/{chatbot_id}", status_code=204)
def delete_chatbot(
    chatbot_id: UUID,
    user: UserDep,
    kb_service: KnowledgebaseServiceDep,
) -> dict[str, Any]:
    """Delete a chatbot and its associated knowledge base and datasource."""
    chatbot_repo = ChatbotRepository(session)

    chatbot = chatbot_repo.get(UUID(chatbot_id))
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    avatar_path = chatbot.avatar_storage_path
    kb_id = chatbot.knowledge_base_id
    scheduler_service.unschedule_chatbot_reindex(chatbot.id)
    # Chatbot.knowledge_base_id has a RESTRICT FK on KnowledgeBase, so the
    # chatbot row must be deleted before the KB
    chatbot_repo.delete_with_sessions(UUID(chatbot_id))

    if avatar_path:
        try:
            StorageManager().delete_file(avatar_path)
        except Exception as e:
            logger.warning(f"Failed to delete avatar {avatar_path}: {e}")

    try:
        kb_result = kb_service.delete_knowledgebase_with_validation(
            kb_id=str(kb_id), user=user
        )
        if kb_result.get("vector_index_error"):
            logger.warning(
                f"Vector index cleanup warning for KB {kb_id}: "
                f"{kb_result['vector_index_error']}"
            )
        if kb_result.get("s3_errors"):
            logger.warning(
                f"S3 cleanup errors for KB {kb_id}: {kb_result['s3_errors']}"
            )
        logger.info(f"Deleted chatbot {chatbot_id} and its knowledge base {kb_id}")
    except Exception as e:
        logger.error(f"Chatbot deleted but KB cleanup failed: {str(e)}")

    return {
        "message": "Chatbot deleted successfully",
        "chatbot_id": chatbot_id,
    }
