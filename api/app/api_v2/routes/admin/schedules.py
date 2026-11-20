"""Admin view of scheduled chatbot reindexes, and turning one off.

Flags scheduled chatbots nobody chatted with recently: their Moodle and web
sources keep being re-synced for nothing.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query

from app.api_v2.deps import AdminUser, SessionDep
from app.models.tables import Chatbot
from app.services.admin_schedule_service import list_scheduled_chatbots
from app.services.chatbot_service import build_reindex_schedule
from app.services.scheduler_service import disable_chatbot_reindex_schedule

from .router import router
from .schemas import (
    ChatbotRef,
    OwnerRef,
    ScheduledChatbotResponse,
    ScheduledChatbotsResponse,
)

logger = logging.getLogger(__name__)


@router.get("/admin/schedules")
def get_scheduled_chatbots(
    session: SessionDep,
    _user: AdminUser,
    inactive_days: Annotated[int, Query(ge=1, le=365)],
) -> ScheduledChatbotsResponse:
    """Every chatbot with a reindex schedule, flagged inactive when nobody
    chatted with it in the last ``inactive_days`` days. Inactive ones first."""
    since = datetime.now(UTC) - timedelta(days=inactive_days)
    return ScheduledChatbotsResponse(
        inactive_days=inactive_days,
        rows=[
            ScheduledChatbotResponse(
                chatbot=ChatbotRef(id=row.chatbot.id, name=row.chatbot.name),
                owner=OwnerRef(
                    id=row.owner.id, email=row.owner.email, name=row.owner.name
                ),
                schedule=build_reindex_schedule(row.chatbot),
                chat_request_count=row.chatbot.chat_request_count,
                last_chat_at=row.chatbot.last_chat_request_at,
                last_sync=row.last_sync,
                inactive=row.inactive,
            )
            for row in list_scheduled_chatbots(session, since)
        ],
    )


@router.delete("/admin/schedules/{chatbot_id}", status_code=204)
def disable_schedule(chatbot_id: UUID, session: SessionDep, user: AdminUser) -> None:
    """Turn off a chatbot's reindex schedule, whoever owns it."""
    chatbot = session.get(Chatbot, chatbot_id)
    if chatbot is None:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    disable_chatbot_reindex_schedule(session, chatbot)
    logger.info(
        "Admin disabled reindex schedule",
        extra={
            "admin_id": str(user.id),
            "chatbot_id": str(chatbot.id),
            "owner_id": str(chatbot.owner_id),
        },
    )
