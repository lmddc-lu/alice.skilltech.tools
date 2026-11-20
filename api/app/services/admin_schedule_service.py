"""Chatbots with a scheduled reindex, for the admin panel.

A scheduled reindex re-syncs the chatbot's Moodle courses and web pages
(docling, embeddings) every week or month whether or not anyone uses the
chatbot. A scheduled chatbot is inactive when no chat request reached it
since a cutoff. ``Chatbot.last_chat_request_at`` exists since 2026-07-02, so
a chatbot whose last chat is older than that has no date and counts as
inactive.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, or_
from sqlmodel import Session, col, select

from app.models.tables import Chatbot, KnowledgeBase, User


@dataclass(frozen=True)
class ScheduledChatbot:
    chatbot: Chatbot
    owner: User
    # last sync of the chatbot's knowledge base, scheduled or manual
    last_sync: datetime | None
    inactive: bool


def _inactive_since(since: datetime) -> ColumnElement[bool]:
    """SQL condition: no chat request recorded at or after ``since``."""
    last_chat = col(Chatbot.last_chat_request_at)
    return or_(last_chat.is_(None), last_chat < since)


def list_scheduled_chatbots(
    session: Session, inactive_since: datetime
) -> list[ScheduledChatbot]:
    """Every chatbot with its reindex schedule on, inactive ones first.

    Within each group the chatbot with the oldest (or no) last chat comes first.
    """
    inactive = _inactive_since(inactive_since)
    rows = session.exec(
        select(Chatbot, User, col(KnowledgeBase.last_sync), inactive)
        .join(User, col(User.id) == col(Chatbot.owner_id))
        .join(KnowledgeBase, col(KnowledgeBase.id) == col(Chatbot.knowledge_base_id))
        .where(col(Chatbot.reindex_schedule_enabled).is_(True))
        .order_by(
            inactive.desc(),
            col(Chatbot.last_chat_request_at).asc().nulls_first(),
            col(Chatbot.name),
        )
    ).all()
    return [
        ScheduledChatbot(
            chatbot=chatbot, owner=owner, last_sync=last_sync, inactive=bool(flag)
        )
        for chatbot, owner, last_sync, flag in rows
    ]
