"""Tests for deleting a chatbot.

Deleting a chatbot removes its row, its knowledge base and both branding
objects (avatar and header logo) from the object store.
"""

from unittest.mock import MagicMock

import pytest
from sqlmodel import Session

from app.api_v2.routes.chatbots.lifecycle import delete_chatbot
from app.core.storage import StorageManager
from app.models.tables import Chatbot, KnowledgeBase, User
from app.services import knowledgebase_service
from app.services.chatbot_service import ChatbotService
from app.tests.supervised_factories import make_chatbot

AVATAR_PATH = "alice/users/u/chatbots/c/avatar/a.png"
LOGO_PATH = "alice/users/u/chatbots/c/header-logo/l.png"


def test_delete_removes_chatbot_knowledge_base_and_branding_objects(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    deleted_objects = MagicMock(return_value=True)
    monkeypatch.setattr(StorageManager, "delete_file", deleted_objects)
    # the vector index lives in the RAG pipeline, out of reach here
    monkeypatch.setattr(
        knowledgebase_service,
        "delete_knowledge_by_local_id",
        MagicMock(return_value=True),
    )
    chatbot = make_chatbot(db, test_user)
    chatbot.avatar_storage_path = AVATAR_PATH
    chatbot.header_logo_storage_path = LOGO_PATH
    db.commit()
    chatbot_id = chatbot.id
    kb_id = chatbot.knowledge_base_id

    delete_chatbot(chatbot_id, test_user, ChatbotService(db))

    assert db.get(Chatbot, chatbot_id) is None
    assert db.get(KnowledgeBase, kb_id) is None
    deleted_paths = {call.args[0] for call in deleted_objects.call_args_list}
    assert deleted_paths == {AVATAR_PATH, LOGO_PATH}
