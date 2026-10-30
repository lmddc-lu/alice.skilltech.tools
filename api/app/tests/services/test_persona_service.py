import uuid

import pytest

from app.models.enums import ChatbotPersonaType
from app.models.tables import Chatbot
from app.services.persona_service import (
    ASSISTANT_PERSONA,
    STUDY_COMPANION_PERSONA,
    TEACHER_PERSONA,
    get_persona_for_chatbot,
)


def _chatbot(persona_type: str, persona: str | None) -> Chatbot:
    return Chatbot(
        name="cb",
        owner_id=uuid.uuid4(),
        knowledge_base_id=uuid.uuid4(),
        persona_type=persona_type,
        custom_persona=persona,
    )


@pytest.mark.parametrize(
    ("persona_type", "expected"),
    [
        (ChatbotPersonaType.ASSISTANT.value, ASSISTANT_PERSONA),
        (ChatbotPersonaType.TEACHER.value, TEACHER_PERSONA),
        (ChatbotPersonaType.STUDYCOMPANION.value, STUDY_COMPANION_PERSONA),
    ],
)
def test_preset_persona_types_return_their_prompt(
    persona_type: str, expected: str
) -> None:
    assert get_persona_for_chatbot(_chatbot(persona_type, None)) == expected


def test_preset_persona_ignores_stored_custom_text() -> None:
    chatbot = _chatbot(ChatbotPersonaType.ASSISTANT.value, "leftover custom text")
    assert get_persona_for_chatbot(chatbot) == ASSISTANT_PERSONA


def test_custom_persona_returns_the_chatbot_text() -> None:
    chatbot = _chatbot(ChatbotPersonaType.CUSTOM.value, "You are a pirate.")
    assert get_persona_for_chatbot(chatbot) == "You are a pirate."


def test_custom_persona_without_text_returns_none() -> None:
    assert (
        get_persona_for_chatbot(_chatbot(ChatbotPersonaType.CUSTOM.value, None)) is None
    )


def test_unknown_persona_type_falls_back_to_assistant() -> None:
    assert (
        get_persona_for_chatbot(_chatbot("something-else", None)) == ASSISTANT_PERSONA
    )


def test_missing_chatbot_returns_none() -> None:
    assert get_persona_for_chatbot(None) is None


def test_default_persona_type_is_assistant() -> None:
    chatbot = Chatbot(name="cb", owner_id=uuid.uuid4(), knowledge_base_id=uuid.uuid4())
    assert chatbot.persona_type == ChatbotPersonaType.ASSISTANT
    assert get_persona_for_chatbot(chatbot) == ASSISTANT_PERSONA
