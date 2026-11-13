"""Tests for renaming a library file.

The new name is written on the file's chunks in every linked chatbot's index
before the library saves it, so citations show it without a re-index.
"""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.chatbots.schemas import ChatbotSourcesUpdate
from app.api_v2.routes.chatbots.sources import set_chatbot_sources
from app.api_v2.routes.library import files as library_files
from app.api_v2.routes.library.schemas import LibraryFileRename
from app.models.tables import Chatbot, UploadedFile, User
from app.services.indexing_service import IndexingService
from app.services.library_service import LibraryService
from app.services.rag_service import IndexedFileRenameError
from app.tests.supervised_factories import make_chatbot


async def _linked_file(
    db: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> tuple[UploadedFile, Chatbot]:
    monkeypatch.setattr(
        IndexingService, "trigger_reindex_safe", AsyncMock(return_value=(True, None))
    )
    chatbot = make_chatbot(db, user)
    pool = LibraryService(db).get_or_create_file_pool(user)
    uploaded = UploadedFile(
        datasource_id=pool.id,
        original_filename="scan_0042.pdf",
        stored_filename="scan_0042.pdf",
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
        user,
    )
    return uploaded, chatbot


async def test_rename_updates_linked_indexes_then_library_keeping_extension(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploaded, chatbot = await _linked_file(db, test_user, monkeypatch)
    rename_indexed_file = AsyncMock(return_value=4)
    monkeypatch.setattr(library_files, "rename_indexed_file", rename_indexed_file)

    info = await library_files.rename_library_file(
        uploaded.id, LibraryFileRename(name="  Syllabus 2026 "), db, test_user
    )

    assert info.filename == "Syllabus 2026.pdf"
    assert [c.id for c in info.linked_chatbots] == [chatbot.id]
    rename_indexed_file.assert_awaited_once_with(
        index_name=str(chatbot.knowledge_base_id),
        file_id=str(uploaded.id),
        file_name="Syllabus 2026.pdf",
    )
    db.refresh(uploaded)
    assert uploaded.original_filename == "Syllabus 2026.pdf"


async def test_rename_fails_and_keeps_old_name_when_an_index_cannot_be_updated(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploaded, _ = await _linked_file(db, test_user, monkeypatch)
    monkeypatch.setattr(
        library_files,
        "rename_indexed_file",
        AsyncMock(side_effect=IndexedFileRenameError("qdrant down")),
    )

    with pytest.raises(HTTPException) as exc:
        await library_files.rename_library_file(
            uploaded.id, LibraryFileRename(name="Syllabus.pdf"), db, test_user
        )

    assert exc.value.status_code == 502
    db.refresh(uploaded)
    assert uploaded.original_filename == "scan_0042.pdf"
