"""Tests for the owner view of a chatbot, as returned by the chatbot endpoints.

custom_persona reads and writes the same stored value: switching to a preset
keeps the owner's own prompt, and preset prompts never reach the client.
"""

from collections.abc import Iterator

import pytest
from sqlmodel import Session

from app.api_v2.routes.chatbots.creation import create_chatbot
from app.api_v2.routes.chatbots.jobs import cancel_chatbot_indexing
from app.api_v2.routes.chatbots.lifecycle import update_chatbot
from app.api_v2.routes.chatbots.listing import get_chatbot
from app.api_v2.routes.chatbots.schemas import ChatbotCreate, ChatbotUpdate
from app.core.rate_limit import limiter
from app.models.enums import (
    ChatbotAccessLevel,
    ChatbotPersonaType,
    InterfaceLanguage,
    KnowledgeBaseStatus,
    SyncErrorCode,
)
from app.models.tables import Chatbot, User
from app.services.chatbot_service import ChatbotService
from app.services.persona_service import ASSISTANT_PERSONA, get_persona_for_chatbot
from app.tests.supervised_factories import make_chatbot, make_request

CUSTOM_PROMPT = "You are a friendly history tutor."


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


def test_create_makes_a_private_chatbot_on_its_own_knowledge_base(
    db: Session, test_user: User
) -> None:
    details = create_chatbot(
        make_request("POST", {}, {}),
        ChatbotCreate(
            name="Biologie",
            persona_type=ChatbotPersonaType.TEACHER,
            prompt_suggestions={
                InterfaceLanguage.FR: ["Qu'est-ce que l'osmose ?"],
                InterfaceLanguage.EN: [],
            },
            opening_question={InterfaceLanguage.DE: "Welches Kapitel?"},
            cite_sources=False,
        ),
        test_user,
        ChatbotService(db),
    )

    assert details.name == "Biologie"
    assert details.persona_type == ChatbotPersonaType.TEACHER
    # a language with an empty list is stored as having none
    assert details.prompt_suggestions == {
        InterfaceLanguage.FR: ["Qu'est-ce que l'osmose ?"]
    }
    assert details.opening_question == {InterfaceLanguage.DE: "Welches Kapitel?"}
    assert details.cite_sources is False
    assert details.access_level == ChatbotAccessLevel.PRIVATE
    chatbot = db.get(Chatbot, details.id)
    assert chatbot is not None
    assert chatbot.owner_id == test_user.id
    assert chatbot.knowledge_base.name == "KB: Biologie"
    assert chatbot.knowledge_base.user_id == test_user.id


def test_switching_to_a_preset_keeps_the_custom_persona(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    service = ChatbotService(db)

    update_chatbot(
        chatbot.id,
        ChatbotUpdate(
            persona_type=ChatbotPersonaType.CUSTOM, custom_persona=CUSTOM_PROMPT
        ),
        test_user,
        service,
    )
    update_chatbot(
        chatbot.id,
        ChatbotUpdate(persona_type=ChatbotPersonaType.ASSISTANT),
        test_user,
        service,
    )

    details = get_chatbot(chatbot.id, test_user, service)
    assert details.persona_type == ChatbotPersonaType.ASSISTANT
    assert details.custom_persona == CUSTOM_PROMPT
    assert ASSISTANT_PERSONA not in details.model_dump_json()

    db.refresh(chatbot)
    assert get_persona_for_chatbot(chatbot) == ASSISTANT_PERSONA


def test_details_of_a_new_chatbot(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)

    details = get_chatbot(chatbot.id, test_user, ChatbotService(db))

    assert details.custom_persona is None
    assert details.api_token == chatbot.token
    assert details.prompt_suggestions == {}
    assert details.opening_question == {}
    assert details.last_sync_error is None
    assert details.reindex_schedule.enabled is False
    assert details.branding.avatar_url is None
    assert details.datasource_types == []


async def test_cancel_indexing_returns_the_cancelled_chatbot(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    chatbot.knowledge_base.status = KnowledgeBaseStatus.PROCESSING
    db.commit()

    details = await cancel_chatbot_indexing(
        chatbot.id, db, test_user, ChatbotService(db)
    )

    assert details.status == KnowledgeBaseStatus.ERROR
    assert details.last_sync_error == SyncErrorCode.CANCELLED
