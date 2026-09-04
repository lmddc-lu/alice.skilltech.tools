"""Tests for the user library: pool lifecycle, link lookups, and the
KB deletion/clearing semantics that keep library items alive."""

from __future__ import annotations

import json
import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.models.enums import ChatbotPersonaType, KnowledgeBaseStatus, SourceType
from app.models.tables import (
    Chatbot,
    DataSource,
    KnowledgeBase,
    KnowledgeBaseDatasourceLink,
    UploadedFile,
    User,
)
from app.services.knowledgebase_service import KnowledgebaseService
from app.services.library_service import LibraryService

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _kb(db: Session, user: User, name: str = "kb") -> KnowledgeBase:
    kb = KnowledgeBase(name=name, user_id=user.id)
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return kb


def _chatbot(db: Session, user: User, kb: KnowledgeBase, name: str = "cb") -> Chatbot:
    chatbot = Chatbot(
        name=name,
        owner_id=user.id,
        knowledge_base_id=kb.id,
        persona_type=ChatbotPersonaType.ASSISTANT.value,
    )
    db.add(chatbot)
    db.commit()
    db.refresh(chatbot)
    return chatbot


def _uploaded_file(db: Session, ds: DataSource, name: str = "x.pdf") -> UploadedFile:
    uf = UploadedFile(
        datasource_id=ds.id,
        original_filename=name,
        stored_filename=name,
        file_size=100,
        mime_type="application/pdf",
        file_hash="h",
        storage_path=f"alice/users/{ds.owner_id}/library/{name}",
    )
    db.add(uf)
    db.commit()
    db.refresh(uf)
    return uf


def _link(
    db: Session,
    kb: KnowledgeBase,
    ds: DataSource,
    selections: list[str],
) -> KnowledgeBaseDatasourceLink:
    link = KnowledgeBaseDatasourceLink(
        knowledge_base_id=kb.id,
        datasource_id=ds.id,
        selection=json.dumps(selections),
    )
    db.add(link)
    db.commit()
    return link


# ---------------------------------------------------------------------------
# File pool
# ---------------------------------------------------------------------------


def test_get_file_pool_absent(db: Session, test_user: User) -> None:
    assert LibraryService(db).get_file_pool(test_user) is None


def test_get_or_create_file_pool_is_idempotent(db: Session, test_user: User) -> None:
    library = LibraryService(db)
    pool = library.get_or_create_file_pool(test_user)
    again = library.get_or_create_file_pool(test_user)

    assert pool.id == again.id
    assert pool.source_type == SourceType.FILE
    assert pool.owner_id == test_user.id


def test_get_owned_file_rejects_foreign_file(db: Session, test_user: User) -> None:
    other = User(email="other@example.com", provider_id="p2")
    db.add(other)
    db.commit()
    db.refresh(other)

    foreign_pool = LibraryService(db).get_or_create_file_pool(other)
    foreign_file = _uploaded_file(db, foreign_pool)

    with pytest.raises(HTTPException) as exc:
        LibraryService(db).get_owned_file(test_user, foreign_file.id)
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Link lookups
# ---------------------------------------------------------------------------


def test_get_chatbots_linking_file(db: Session, test_user: User) -> None:
    library = LibraryService(db)
    pool = library.get_or_create_file_pool(test_user)
    linked = _uploaded_file(db, pool, "linked.pdf")
    unlinked = _uploaded_file(db, pool, "unlinked.pdf")

    kb_a = _kb(db, test_user, "kb-a")
    kb_b = _kb(db, test_user, "kb-b")
    bot_a = _chatbot(db, test_user, kb_a, "bot-a")
    bot_b = _chatbot(db, test_user, kb_b, "bot-b")
    _link(db, kb_a, pool, [f"file:{linked.id}"])
    _link(db, kb_b, pool, [f"file:{linked.id}"])

    linking = {c.id for c in library.get_chatbots_linking_file(linked.id)}
    assert linking == {bot_a.id, bot_b.id}
    assert library.get_chatbots_linking_file(unlinked.id) == []


def test_get_linked_chatbots_by_file_map(db: Session, test_user: User) -> None:
    library = LibraryService(db)
    pool = library.get_or_create_file_pool(test_user)
    file_a = _uploaded_file(db, pool, "a.pdf")
    file_b = _uploaded_file(db, pool, "b.pdf")

    kb = _kb(db, test_user)
    bot = _chatbot(db, test_user, kb)
    _link(db, kb, pool, [f"file:{file_a.id}"])

    linked_map = library.get_linked_chatbots_by_file(pool.id)
    assert [c.id for c in linked_map[file_a.id]] == [bot.id]
    assert file_b.id not in linked_map


def test_get_chatbots_linking_datasource(db: Session, test_user: User) -> None:
    library = LibraryService(db)
    moodle_ds = DataSource(
        name="conn", source_type=SourceType.MOODLE.value, owner_id=test_user.id
    )
    db.add(moodle_ds)
    db.commit()
    db.refresh(moodle_ds)

    kb = _kb(db, test_user)
    bot = _chatbot(db, test_user, kb)
    _link(db, kb, moodle_ds, ["course:3"])

    assert [c.id for c in library.get_chatbots_linking_datasource(moodle_ds.id)] == [
        bot.id
    ]


# ---------------------------------------------------------------------------
# KB content check and clearing
# ---------------------------------------------------------------------------


def test_knowledge_base_has_content(db: Session, test_user: User) -> None:
    library = LibraryService(db)
    kb_service = KnowledgebaseService(db)
    pool = library.get_or_create_file_pool(test_user)
    uf = _uploaded_file(db, pool)

    empty_kb = _kb(db, test_user, "empty")
    assert kb_service.knowledge_base_has_content(empty_kb.id) is False

    linked_empty_kb = _kb(db, test_user, "linked-empty")
    _link(db, linked_empty_kb, pool, [])
    assert kb_service.knowledge_base_has_content(linked_empty_kb.id) is False

    full_kb = _kb(db, test_user, "full")
    _link(db, full_kb, pool, [f"file:{uf.id}"])
    assert kb_service.knowledge_base_has_content(full_kb.id) is True


def test_clear_knowledgebase_index_resets_state(db: Session, test_user: User) -> None:
    kb = _kb(db, test_user)
    kb.index_manifest = '{"v": 1}'
    kb.status = KnowledgeBaseStatus.PROCESSING
    kb.last_sync_error = "failed"
    db.commit()

    with patch(
        "app.services.knowledgebase_service.delete_knowledge_by_local_id",
        return_value=True,
    ) as delete_index:
        cleared = KnowledgebaseService(db).clear_knowledgebase_index(kb.id)

    delete_index.assert_called_once_with(str(kb.id))
    assert cleared is True
    db.refresh(kb)
    assert kb.index_manifest is None
    assert kb.status == KnowledgeBaseStatus.READY
    assert kb.last_sync_error is None


# ---------------------------------------------------------------------------
# KB deletion keeps library items
# ---------------------------------------------------------------------------


def test_delete_knowledgebase_keeps_datasources_and_files(
    db: Session, test_user: User
) -> None:
    library = LibraryService(db)
    pool = library.get_or_create_file_pool(test_user)
    uf = _uploaded_file(db, pool)

    kb = _kb(db, test_user)
    _link(db, kb, pool, [f"file:{uf.id}"])

    with patch(
        "app.services.knowledgebase_service.delete_knowledge_by_local_id",
        return_value=True,
    ):
        result = KnowledgebaseService(db).delete_knowledgebase_with_validation(
            kb_id=str(kb.id), user=test_user
        )

    assert result["links_deleted"] == 1
    assert db.get(KnowledgeBase, kb.id) is None
    # the link rows go with the KB
    remaining_links = db.exec(
        select(KnowledgeBaseDatasourceLink).where(
            KnowledgeBaseDatasourceLink.knowledge_base_id == kb.id
        )
    ).all()
    assert remaining_links == []
    # library items survive the KB
    assert db.get(DataSource, pool.id) is not None
    assert db.get(UploadedFile, uf.id) is not None


def test_delete_knowledgebase_blocked_while_chatbot_links_it(
    db: Session, test_user: User
) -> None:
    kb = _kb(db, test_user)
    _chatbot(db, test_user, kb)

    with pytest.raises(HTTPException) as exc:
        KnowledgebaseService(db).delete_knowledgebase_with_validation(
            kb_id=str(kb.id), user=test_user
        )
    assert exc.value.status_code == 409


def test_delete_knowledgebase_missing_id(db: Session, test_user: User) -> None:
    with pytest.raises(HTTPException) as exc:
        KnowledgebaseService(db).delete_knowledgebase_with_validation(
            kb_id=str(uuid.uuid4()), user=test_user
        )
    assert exc.value.status_code == 404
