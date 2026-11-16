"""Tests for ``PUT /chatbots/{id}/sources``.

One save sets every source family and starts at most one synchronization:
saving files and web pages through separate requests started two parallel
syncs of the same knowledge base, which then raced on its Qdrant collection.
"""

import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.chatbots.schemas import (
    ChatbotMoodleSourceLink,
    ChatbotSourcesUpdate,
)
from app.api_v2.routes.chatbots.sources import (
    get_chatbot_sources,
    set_chatbot_sources,
)
from app.models.enums import SourceType
from app.models.tables import Chatbot, DataSource, LibraryUrl, UploadedFile, User
from app.services.indexing_service import IndexingService
from app.services.library_service import LibraryService
from app.tests.supervised_factories import make_chatbot


@pytest.fixture
def reindex(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    trigger = AsyncMock(return_value=(True, None))
    monkeypatch.setattr(IndexingService, "trigger_reindex_safe", trigger)
    return trigger


def _library_file(db: Session, user: User) -> UploadedFile:
    pool = LibraryService(db).get_or_create_file_pool(user)
    uploaded = UploadedFile(
        datasource_id=pool.id,
        original_filename="test.txt",
        stored_filename="test.txt",
        file_size=3,
        mime_type="text/plain",
        file_hash="abc",
    )
    db.add(uploaded)
    db.commit()
    db.refresh(uploaded)
    return uploaded


def _library_url(db: Session, user: User) -> LibraryUrl:
    pool = LibraryService(db).get_or_create_url_pool(user)
    library_url = LibraryUrl(datasource_id=pool.id, url="https://example.org/plan")
    db.add(library_url)
    db.commit()
    db.refresh(library_url)
    return library_url


def _moodle_connection(db: Session, user: User) -> DataSource:
    datasource = DataSource(
        name="Moodle", source_type=SourceType.MOODLE, owner_id=user.id
    )
    db.add(datasource)
    db.commit()
    db.refresh(datasource)
    return datasource


def _full_update(
    uploaded: UploadedFile, library_url: LibraryUrl, moodle: DataSource
) -> ChatbotSourcesUpdate:
    return ChatbotSourcesUpdate(
        file_ids=[uploaded.id],
        url_ids=[library_url.id],
        moodle=[ChatbotMoodleSourceLink(datasource_id=moodle.id, course_ids=["3"])],
    )


async def test_one_save_links_every_family_and_syncs_once(
    db: Session, test_user: User, reindex: AsyncMock
) -> None:
    chatbot: Chatbot = make_chatbot(db, test_user)
    update = _full_update(
        _library_file(db, test_user),
        _library_url(db, test_user),
        _moodle_connection(db, test_user),
    )

    response = await set_chatbot_sources(chatbot.id, update, db, test_user)

    assert response.changed is True
    assert response.reindexing is True
    reindex.assert_awaited_once()
    saved = get_chatbot_sources(chatbot.id, db, test_user)
    assert saved.file_ids == update.file_ids
    assert saved.url_ids == update.url_ids
    assert saved.moodle == update.moodle


async def test_saving_unchanged_links_starts_no_sync(
    db: Session, test_user: User, reindex: AsyncMock
) -> None:
    chatbot = make_chatbot(db, test_user)
    update = _full_update(
        _library_file(db, test_user),
        _library_url(db, test_user),
        _moodle_connection(db, test_user),
    )
    await set_chatbot_sources(chatbot.id, update, db, test_user)
    reindex.reset_mock()

    response = await set_chatbot_sources(chatbot.id, update, db, test_user)

    assert response.changed is False
    assert response.reindexing is False
    reindex.assert_not_awaited()


async def test_unknown_id_rejects_the_whole_save(
    db: Session, test_user: User, reindex: AsyncMock
) -> None:
    chatbot = make_chatbot(db, test_user)
    library_url = _library_url(db, test_user)
    update = ChatbotSourcesUpdate(
        file_ids=[uuid.uuid4()], url_ids=[library_url.id], moodle=[]
    )

    with pytest.raises(HTTPException) as exc_info:
        await set_chatbot_sources(chatbot.id, update, db, test_user)

    assert exc_info.value.status_code == 404
    # the valid web page was not linked either
    saved = get_chatbot_sources(chatbot.id, db, test_user)
    assert saved.url_ids == []
    reindex.assert_not_awaited()
