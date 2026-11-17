"""Tests for what a chatbot archive exports and how its manifest is read.

Every Chatbot column must be classified as exported or excluded, so a new
column or secret is never exported without a decision. The export message
holds no credential. Unknown manifest keys are ignored, so a newer archive
with extra optional fields still reads, and chatbot fields that break the
target's limits are item problems, keyed by field.
"""

import json
import types
from typing import Union, get_args, get_origin

from pydantic import BaseModel

from app.models.enums import ImportProblemReason
from app.models.tables import Chatbot
from app.services.chatbot_archive_models import (
    EXCLUDED_CHATBOT_FIELDS,
    EXPORTED_CHATBOT_FIELDS,
    ArchiveManifest,
    ExportJobMessage,
    ManifestChatbot,
    validate_chatbot_fields,
)

SECRET_WORDS = ("token", "password", "secret", "credential")


def _chatbot(**overrides: object) -> dict[str, object]:
    chatbot: dict[str, object] = {
        "name": "Biology helper",
        "description": "Week 1-6",
        "persona_type": "teacher",
        "custom_persona": None,
        "prompt_suggestions": {"en": ["What is osmosis?"]},
        "opening_question": {},
        "cite_sources": True,
        "force_ocr": False,
        "persist_session": False,
        "pii_filter_enabled": False,
        "accent_color": "#1a73e8",
        "avatar_path": "chatbot/avatar.png",
        "header_logo_path": None,
        "reindex_schedule": {
            "frequency": "weekly",
            "day_of_week": 0,
            "day_of_month": None,
            "hour": 6,
            "minute": 0,
        },
    }
    chatbot.update(overrides)
    return chatbot


def _nested_models(annotation: object) -> list[type[BaseModel]]:
    """Pydantic models inside a field annotation, through lists and unions."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    if get_origin(annotation) in (list, Union, types.UnionType):
        return [m for arg in get_args(annotation) for m in _nested_models(arg)]
    return []


def _field_names(model: type[BaseModel]) -> set[str]:
    names: set[str] = set()
    for name, field in model.model_fields.items():
        names.add(name)
        for nested in _nested_models(field.annotation):
            names |= _field_names(nested)
    return names


def test_every_chatbot_column_is_classified_once() -> None:
    columns = set(Chatbot.__table__.columns.keys())  # type: ignore[attr-defined]

    assert not EXPORTED_CHATBOT_FIELDS & EXCLUDED_CHATBOT_FIELDS
    assert columns == EXPORTED_CHATBOT_FIELDS | EXCLUDED_CHATBOT_FIELDS
    assert {"password_hash", "token"} <= EXCLUDED_CHATBOT_FIELDS


def test_export_message_has_no_field_for_a_credential() -> None:
    names = _field_names(ExportJobMessage)

    assert "moodle_domain" in names  # the walk reaches nested models
    assert not [n for n in names if any(word in n for word in SECRET_WORDS)]


def test_unknown_manifest_keys_are_ignored() -> None:
    raw = {
        "format": "alice-chatbot-archive",
        "schema_version": 2,
        "exported_at": "2026-10-30T14:00:00Z",
        "source_timezone": "Europe/Luxembourg",
        "added_later": {"anything": True},
        "chatbot": _chatbot(added_later="x"),
        "files": [
            {
                "path": "files/syllabus.pdf",
                "original_filename": "syllabus.pdf",
                "size": 182044,
                "sha256": "abc",
                "mime_type": "application/pdf",
                "is_free_text": False,
                "knowledge_only": False,
                "added_later": 1,
            }
        ],
        "moodle_courses": [
            {
                "course_name": "Biology",
                "moodle_url": "https://moodle.example.org",
                "last_synced_at": "2026-10-23T06:02:11Z",
                "items": [
                    {
                        "path": "moodle/Biology/Week 1.html",
                        "display_name": "Week 1.html",
                        "size": 2210,
                        "sha256": "def",
                        "mime_type": "text/html",
                        "kind": "text",
                        "importable": True,
                        "not_importable_reason": None,
                        "added_later": None,
                    }
                ],
            }
        ],
        "urls": [
            {"url": "https://example.org/osmosis", "crawl_depth": 1, "max_pages": 10}
        ],
    }

    manifest = ArchiveManifest.model_validate_json(json.dumps(raw))

    assert manifest.chatbot.name == "Biology helper"
    assert manifest.moodle_courses[0].items[0].kind == "text"


def test_chatbot_fields_over_the_target_limits_are_item_problems() -> None:
    chatbot = ManifestChatbot.model_validate(
        _chatbot(
            persona_type="pirate",
            custom_persona="x" * 40_001,
            prompt_suggestions={"es": ["¿Qué es la ósmosis?"]},
            accent_color="red",
            header_color="navy",
            reindex_schedule={
                "frequency": "weekly",
                "day_of_week": None,
                "day_of_month": None,
                "hour": 25,
                "minute": 0,
            },
        )
    )

    problems = validate_chatbot_fields(chatbot)

    assert {p.item for p in problems} == {
        "chatbot.persona_type",
        "chatbot.custom_persona",
        "chatbot.prompt_suggestions",
        "chatbot.accent_color",
        "chatbot.header_color",
        "chatbot.reindex_schedule",
    }
    assert {p.reason for p in problems} == {ImportProblemReason.INVALID_FIELD}


def test_weekly_schedule_needs_a_day_of_week() -> None:
    chatbot = ManifestChatbot.model_validate(
        _chatbot(
            reindex_schedule={
                "frequency": "weekly",
                "day_of_week": None,
                "day_of_month": None,
                "hour": 6,
                "minute": 0,
            }
        )
    )

    [problem] = validate_chatbot_fields(chatbot)

    assert problem.item == "chatbot.reindex_schedule"
    assert problem.detail == "day_of_week is required for weekly frequency"


def test_valid_chatbot_fields_have_no_problem() -> None:
    assert validate_chatbot_fields(ManifestChatbot.model_validate(_chatbot())) == []
