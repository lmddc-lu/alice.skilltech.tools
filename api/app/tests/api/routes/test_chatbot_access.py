"""Tests for the chatbot access rules on the owner and public endpoints.

Access level ``password`` is only saved together with a password, and file
previews follow the chat rule, so a disabled chatbot's files stay private.
Only the owner can delete a chatbot. A chatbot without content says so before
and during a chat, and only its owner is offered to add sources.
"""

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.chatbots.files import preview_file
from app.api_v2.routes.chatbots.lifecycle import delete_chatbot, update_chatbot
from app.api_v2.routes.chatbots.listing import get_chatbot_info
from app.api_v2.routes.chatbots.schemas import ChatbotUpdate
from app.models.enums import ChatbotAccessLevel, UserRole
from app.models.tables import Chatbot, User
from app.services.chat_preflight import CHATBOT_NO_CONTENT, ensure_chatbot_ready
from app.services.chatbot_service import ChatbotService
from app.tests.supervised_factories import error_detail, make_chatbot


def test_password_access_level_requires_a_password(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    service = ChatbotService(db)

    with pytest.raises(HTTPException) as exc_info:
        update_chatbot(
            chatbot.id,
            ChatbotUpdate(access_level=ChatbotAccessLevel.PASSWORD),
            test_user,
            service,
        )
    assert exc_info.value.status_code == 400
    db.refresh(chatbot)
    assert chatbot.access_level == ChatbotAccessLevel.PRIVATE

    details = update_chatbot(
        chatbot.id,
        ChatbotUpdate(access_level=ChatbotAccessLevel.PASSWORD, password="hunter2"),
        test_user,
        service,
    )
    assert details.access_level == ChatbotAccessLevel.PASSWORD


def test_disabled_chatbot_files_are_not_previewable_by_visitors(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    chatbot.access_level = ChatbotAccessLevel.PUBLIC
    chatbot.enabled = False
    visitor = User(email="visitor@example.com", role=UserRole.USER.value)
    db.add(visitor)
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        preview_file(chatbot.id, uuid.uuid4(), db, visitor, ChatbotService(db), None)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Chatbot is disabled"


def test_only_the_owner_can_delete_a_chatbot(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    other = User(email="other@example.com", role=UserRole.USER.value)
    db.add(other)
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        delete_chatbot(chatbot.id, other, ChatbotService(db))
    assert exc_info.value.status_code == 403
    assert db.get(Chatbot, chatbot.id) is not None


def test_chatbot_without_content_is_reported_before_and_during_chat(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    visitor = User(email="visitor@example.com", role=UserRole.USER.value)
    db.add(visitor)
    db.commit()

    owner_info = get_chatbot_info(db, chatbot.id, test_user)
    assert owner_info.has_content is False
    assert owner_info.can_edit is True
    assert get_chatbot_info(db, chatbot.id, visitor).can_edit is False
    assert get_chatbot_info(db, chatbot.id, None).can_edit is False

    with pytest.raises(HTTPException) as exc_info:
        ensure_chatbot_ready(db, chatbot)
    assert exc_info.value.status_code == 400
    assert error_detail(exc_info.value) == {
        "code": CHATBOT_NO_CONTENT,
        "message": "This chatbot has no content sources linked yet",
    }
