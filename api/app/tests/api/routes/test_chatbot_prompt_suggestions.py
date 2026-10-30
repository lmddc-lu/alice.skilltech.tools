"""Tests for the prompt suggestion limits on chatbot create and update.

Chatbots share the session limits: per interface language, at most
MAX_PROMPT_SUGGESTIONS suggestions of PROMPT_SUGGESTION_MAX_CHARS characters
each.
"""

import pytest
from pydantic import ValidationError

from app.api_v2.routes.chatbots.schemas import (
    MAX_PROMPT_SUGGESTIONS,
    PROMPT_SUGGESTION_MAX_CHARS,
    ChatbotCreate,
    ChatbotUpdate,
)
from app.models.enums import InterfaceLanguage


def test_accepts_suggestions_within_the_limits() -> None:
    full = ["a" * PROMPT_SUGGESTION_MAX_CHARS] * MAX_PROMPT_SUGGESTIONS
    suggestions = {InterfaceLanguage.FR: full, InterfaceLanguage.EN: full}

    update = ChatbotUpdate.model_validate({"prompt_suggestions": suggestions})

    assert update.prompt_suggestions == suggestions


@pytest.mark.parametrize(
    "suggestions",
    [
        {"fr": ["Question"] * (MAX_PROMPT_SUGGESTIONS + 1)},
        {"en": ["a" * (PROMPT_SUGGESTION_MAX_CHARS + 1)]},
        {"de": ["   "]},
        {"es": ["Pregunta"]},
    ],
)
def test_rejects_suggestions_over_the_limits(suggestions: dict[str, list[str]]) -> None:
    with pytest.raises(ValidationError):
        ChatbotUpdate.model_validate({"prompt_suggestions": suggestions})
    with pytest.raises(ValidationError):
        ChatbotCreate.model_validate(
            {"name": "Histoire", "prompt_suggestions": suggestions}
        )
