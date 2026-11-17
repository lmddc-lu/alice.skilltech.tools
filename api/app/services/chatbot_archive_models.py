"""Models of the chatbot archive: what is exported, and how import reads it.

Validation has two levels. The structural models (ManifestBase,
ArchiveManifest and their parts) check types and shapes only: import's
archive gate refuses a manifest that breaks them, and export builds the
manifest with them, so stored values are exported as they are. The field
check (validate_chatbot_fields) then applies the current field limits, so
a value that broke them is reported as an item problem, not as a broken
archive.

ExportJobMessage is the allowlist of what the API sends the worker for an
export. It is never built from the table models or from the ingestion
message, which carries the Moodle token.
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api_v2.routes.chatbots.schemas import (
    AccentColor,
    ImportProblem,
    LocalizedOpeningQuestion,
    LocalizedPromptSuggestions,
    ReindexScheduleRequest,
    reindex_schedule_rule_error,
)
from app.core.config import settings
from app.models.enums import ChatbotPersonaType, ImportProblemReason
from app.services.chatbot_archive_format import ItemKind, NotImportableReason

# Chatbot columns, as in the "Chatbot fields" table of the design. Every
# column is in exactly one list (pinned by test_chatbot_archive_models.py),
# so a new column cannot be exported until someone classifies it.
EXPORTED_CHATBOT_FIELDS = frozenset(
    {
        "name",
        "description",
        "persona_type",
        "custom_persona",
        "prompt_suggestions",
        "opening_question",
        "cite_sources",
        "force_ocr",
        "persist_session",
        "pii_filter_enabled",
        "accent_color",
        "header_color",
        # exported as image files
        "avatar_storage_path",
        "header_logo_storage_path",
        # exported as reindex_schedule, when enabled
        "reindex_schedule_enabled",
        "reindex_schedule_frequency",
        "reindex_schedule_day_of_week",
        "reindex_schedule_day_of_month",
        "reindex_schedule_hour",
        "reindex_schedule_minute",
    }
)
EXCLUDED_CHATBOT_FIELDS = frozenset(
    {
        # an imported chatbot is private, with no password
        "access_level",
        "password_hash",
        # an imported chatbot is enabled, with API access off and a new token
        "enabled",
        "api_enabled",
        "token",
        # usage counters
        "chat_request_count",
        "last_chat_request_at",
        # set by creation
        "id",
        "owner_id",
        "knowledge_base_id",
        "created_at",
        "updated_at",
        # an imported chatbot comes first on the dashboard
        "position",
    }
)


class _ArchiveModel(BaseModel):
    """Manifest part: strict types, unknown keys ignored, so a newer
    archive with extra optional fields still reads."""

    model_config = ConfigDict(extra="ignore", strict=True)


class ManifestReindexSchedule(_ArchiveModel):
    # stored values are exported as they are, so a frequency missing from
    # an enabled schedule is an item problem on import, not a broken archive
    frequency: str | None
    day_of_week: int | None
    day_of_month: int | None
    hour: int | None
    minute: int


class ManifestChatbot(_ArchiveModel):
    name: str
    description: str | None
    persona_type: str
    custom_persona: str | None
    # per interface language code; a missing language has none
    prompt_suggestions: dict[str, list[str]]
    opening_question: dict[str, str]
    cite_sources: bool
    force_ocr: bool
    persist_session: bool
    pii_filter_enabled: bool
    accent_color: str | None
    # absent from archives exported before chatbots had a header colour
    header_color: str | None = None
    # archive paths of the branding images
    avatar_path: str | None
    header_logo_path: str | None
    # None when the source schedule is disabled
    reindex_schedule: ManifestReindexSchedule | None


class ManifestFile(_ArchiveModel):
    path: str
    original_filename: str
    # size and sha256 are informative; import hashes the bytes it reads
    size: int
    sha256: str
    mime_type: str
    is_free_text: bool
    knowledge_only: bool


class ManifestMoodleItem(_ArchiveModel):
    path: str
    display_name: str
    size: int
    sha256: str
    mime_type: str
    kind: ItemKind
    importable: bool
    not_importable_reason: NotImportableReason | None


class ManifestMoodleCourse(_ArchiveModel):
    course_name: str
    moodle_url: str
    last_synced_at: datetime
    items: list[ManifestMoodleItem]


class ManifestUrl(_ArchiveModel):
    url: str
    crawl_depth: int
    max_pages: int


class ManifestBase(_ArchiveModel):
    """The manifest fields the API fills; sent to the worker as
    ``manifest_base``."""

    format: str
    schema_version: int
    # the source instance's SCHEDULER_TIMEZONE, in which the reindex
    # schedule is read
    source_timezone: str
    chatbot: ManifestChatbot


class ArchiveManifest(ManifestBase):
    """``manifest.json``. The worker adds the export time and the content."""

    exported_at: datetime
    files: list[ManifestFile]
    moodle_courses: list[ManifestMoodleCourse]
    urls: list[ManifestUrl]


class _ImportedChatbotFields(BaseModel):
    """The current limits of the chatbot fields, as on the create and
    update routes."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None
    persona_type: ChatbotPersonaType
    custom_persona: str | None = Field(max_length=settings.CHATBOT_PERSONA_MAX_CHARS)
    prompt_suggestions: LocalizedPromptSuggestions
    opening_question: LocalizedOpeningQuestion
    accent_color: AccentColor | None
    header_color: AccentColor | None


def _reindex_schedule_error(schedule: ManifestReindexSchedule) -> str | None:
    """Why a schedule breaks the PUT /reindex-schedule rules, or None."""
    try:
        request = ReindexScheduleRequest.model_validate(
            {"enabled": True, **schedule.model_dump()}
        )
    except ValidationError as e:
        return "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in e.errors()
        )
    return reindex_schedule_rule_error(request)


def validate_chatbot_fields(chatbot: ManifestChatbot) -> list[ImportProblem]:
    """An invalid_field problem, keyed ``chatbot.<field>``, for each chatbot
    field that breaks the target's current limits."""
    messages: dict[str, list[str]] = {}
    try:
        _ImportedChatbotFields.model_validate(
            chatbot.model_dump(include=set(_ImportedChatbotFields.model_fields))
        )
    except ValidationError as e:
        for error in e.errors():
            field = str(error["loc"][0])
            messages.setdefault(field, []).append(error["msg"])

    if chatbot.reindex_schedule is not None:
        schedule_error = _reindex_schedule_error(chatbot.reindex_schedule)
        if schedule_error is not None:
            messages["reindex_schedule"] = [schedule_error]

    return [
        ImportProblem(
            item=f"chatbot.{field}",
            reason=ImportProblemReason.INVALID_FIELD,
            detail="; ".join(field_messages),
        )
        for field, field_messages in messages.items()
    ]


class _MessageModel(BaseModel):
    """Part of the export message: built by the API, so any field outside
    the allowlist is an error."""

    model_config = ConfigDict(extra="forbid")


class ExportBranding(_MessageModel):
    # storage keys of the branding images, None when not set
    avatar: str | None
    header_logo: str | None


class ExportFile(_MessageModel):
    storage_path: str
    original_filename: str
    mime_type: str
    size: int
    is_free_text: bool
    knowledge_only: bool


class SkippedSelectionReason(StrEnum):
    """Why a link selection is left out of an export; listed in the
    archive's README."""

    FILE_NOT_FOUND = "file_not_found"
    # status other than uploaded, or no storage path
    FILE_NOT_UPLOADED = "file_not_uploaded"
    URL_NOT_FOUND = "url_not_found"


class ExportSkippedSelection(_MessageModel):
    # the link selection string, e.g. "file:<id>"
    selection: str
    reason: SkippedSelectionReason


class ExportMoodleCourse(_MessageModel):
    datasource_id: UUID
    owner_id: UUID
    moodle_domain: str
    course_id: str
    course_name: str
    last_synced_at: datetime


class ExportLibraryRules(_MessageModel):
    """The library's file rules, so the worker marks Moodle items the
    target cannot import."""

    accepted_extensions: list[str]
    max_file_bytes: int


class ExportJobMessage(_MessageModel):
    """The export_jobs message. Holds no credential."""

    job_id: UUID
    owner_id: UUID
    # storage key the worker uploads the zip to
    archive_key: str
    manifest_base: ManifestBase
    # chatbot/settings.md, rendered by the API
    settings_markdown: str
    branding: ExportBranding
    files: list[ExportFile]
    skipped_selections: list[ExportSkippedSelection]
    moodle_courses: list[ExportMoodleCourse]
    urls: list[ManifestUrl]
    library_rules: ExportLibraryRules
