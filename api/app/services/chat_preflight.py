"""Checks every chat entry point runs before streaming an answer."""

from fastapi import HTTPException
from sqlmodel import Session

from app.models.enums import KnowledgeBaseStatus
from app.models.tables import Chatbot, KnowledgeBase
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.services.index_manifest import enforce_index_freshness
from app.services.knowledgebase_service import KnowledgebaseService

# Code of the 400 refusing a chat with a chatbot that has no content linked,
# so the chat pages can say so instead of showing a generic error.
CHATBOT_NO_CONTENT = "chatbot_no_content"


def ensure_chatbot_ready(session: Session, chatbot: Chatbot) -> KnowledgeBase:
    """Return the chatbot's knowledge base once it can answer questions.

    Raises 404 without a knowledge base, 400 while it is not ready or has no
    content linked (an empty knowledge base has no vector collection, so this
    gives a clear reason instead of a missing-index error), and applies the
    index drift policy.
    """
    kb = KnowledgeBaseRepository(session).get(chatbot.knowledge_base_id)
    if not kb:
        raise HTTPException(
            status_code=404, detail="Knowledge base not found for this chatbot"
        )
    if kb.status != KnowledgeBaseStatus.READY:
        raise HTTPException(
            status_code=400,
            detail=f"Chatbot is not ready for chat. Status: {kb.status}",
        )
    if not KnowledgebaseService(session).knowledge_base_has_content(kb.id):
        raise HTTPException(
            status_code=400,
            detail={
                "code": CHATBOT_NO_CONTENT,
                "message": "This chatbot has no content sources linked yet",
            },
        )
    enforce_index_freshness(kb)
    return kb
