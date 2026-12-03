"""Tests for the custom persona length limit.

The persona is part of the system prompt; past the limit the prompt no longer
leaves room for the sources and the conversation in the LLM context window.
"""

import pytest
from pydantic import ValidationError

from app.api_v2.routes.chatbots.schemas import ChatbotCreate, ChatbotUpdate
from app.core.config import settings


def test_persona_up_to_the_limit_is_accepted() -> None:
    update = ChatbotUpdate(custom_persona="a" * settings.CHATBOT_PERSONA_MAX_CHARS)
    assert update.custom_persona is not None


def test_persona_over_the_limit_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ChatbotUpdate(custom_persona="a" * (settings.CHATBOT_PERSONA_MAX_CHARS + 1))


def test_persona_over_the_limit_is_rejected_on_create() -> None:
    with pytest.raises(ValidationError):
        ChatbotCreate(
            name="bot", custom_persona="a" * (settings.CHATBOT_PERSONA_MAX_CHARS + 1)
        )
