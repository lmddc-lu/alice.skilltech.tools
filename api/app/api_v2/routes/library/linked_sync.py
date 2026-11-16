"""Syncing the chatbots that use a library item, after the item changed.

Editing a text entry and refreshing a Moodle connection or a web page from
the library all update every chatbot that uses the item, so the library
never holds newer content than the chatbots answer with.
"""

from sqlmodel import Session

from app.core.broker import broker
from app.models.tables import Chatbot, User
from app.services.indexing_service import IndexingService

from .schemas import LinkedChatbotInfo, LinkedChatbotsSync


async def sync_linked_chatbots(
    session: Session, user: User, chatbots: list[Chatbot]
) -> LinkedChatbotsSync:
    """Start an incremental sync of each chatbot.

    Each sync refreshes the chatbot's Moodle connections and web pages
    before indexing, so a caller refreshing such a source needs no fetch of
    its own. A chatbot whose sync cannot start is reported and the others
    still start.
    """
    indexing_service = IndexingService(broker)
    started: list[LinkedChatbotInfo] = []
    errors: list[str] = []
    for chatbot in sorted(chatbots, key=lambda c: str(c.knowledge_base_id)):
        ok, error = await indexing_service.trigger_reindex_safe(
            session=session,
            knowledge_base_id=chatbot.knowledge_base_id,
            user=user,
            force=False,
            force_ocr=chatbot.force_ocr,
        )
        if ok:
            started.append(LinkedChatbotInfo(id=chatbot.id, name=chatbot.name))
        elif error:
            errors.append(error)
    return LinkedChatbotsSync(chatbots_syncing=started, sync_errors=errors)
