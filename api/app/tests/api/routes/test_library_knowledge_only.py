"""Tests for knowledge-only library files.

A knowledge-only file still feeds a chatbot's answers, but the chat request
lists it so the pipeline never cites it, and end users can never preview it.
"""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.chatbots.files import preview_file
from app.api_v2.routes.chatbots.schemas import ChatbotSourcesUpdate
from app.api_v2.routes.chatbots.sources import set_chatbot_sources
from app.api_v2.routes.library.files import update_library_file_knowledge_only
from app.api_v2.routes.library.schemas import LibraryFileKnowledgeOnlyUpdate
from app.models.tables import UploadedFile, User
from app.services.chatbot_service import ChatbotService
from app.services.indexing_service import IndexingService
from app.services.library_service import LibraryService
from app.tests.supervised_factories import make_chatbot


async def test_knowledge_only_file_is_listed_for_chat_and_not_previewable(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        IndexingService, "trigger_reindex_safe", AsyncMock(return_value=(True, None))
    )
    chatbot = make_chatbot(db, test_user)
    pool = LibraryService(db).get_or_create_file_pool(test_user)
    uploaded = UploadedFile(
        datasource_id=pool.id,
        original_filename="secret.pdf",
        stored_filename="secret.pdf",
        file_size=3,
        mime_type="application/pdf",
        file_hash="abc",
    )
    db.add(uploaded)
    db.commit()
    await set_chatbot_sources(
        chatbot.id,
        ChatbotSourcesUpdate(file_ids=[uploaded.id], url_ids=[], moodle=[]),
        db,
        test_user,
    )
    assert (
        LibraryService(db).get_knowledge_only_file_ids(chatbot.knowledge_base_id) == []
    )

    info = update_library_file_knowledge_only(
        uploaded.id, LibraryFileKnowledgeOnlyUpdate(knowledge_only=True), db, test_user
    )

    assert info.knowledge_only is True
    assert [c.id for c in info.linked_chatbots] == [chatbot.id]
    assert LibraryService(db).get_knowledge_only_file_ids(
        chatbot.knowledge_base_id
    ) == [str(uploaded.id)]
    with pytest.raises(HTTPException) as exc:
        preview_file(chatbot.id, uploaded.id, db, test_user, ChatbotService(db), None)
    assert exc.value.status_code == 403
