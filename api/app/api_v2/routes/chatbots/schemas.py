"""Request/response models used only by the chatbots endpoints."""

import re
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.models.enums import (
    ArchiveErrorCode,
    ChatbotPersonaType,
    ExportBlockReason,
    ExportErrorCode,
    FileStatus,
    ImportProblemReason,
    ImportScheduleOutcome,
    InterfaceLanguage,
    JobFileErrorCode,
    JobFileState,
    JobStatus,
    PiiChoice,
    ReindexFrequency,
)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _check_hex_color(value: str) -> str:
    if not _HEX_COLOR_RE.match(value):
        raise ValueError("Color must be a #rrggbb hex string")
    return value


# a chat-interface branding colour, applied by the frontend as a CSS value
AccentColor = Annotated[str, AfterValidator(_check_hex_color)]

# Mirrored by OPENING_QUESTION_MAX_CHARS in the frontend (core/chat-limits.ts).
OPENING_QUESTION_MAX_CHARS = 500
OpeningQuestion = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=OPENING_QUESTION_MAX_CHARS
    ),
]


# Shared by chatbots and supervised sessions. Mirrored by MAX_PROMPT_SUGGESTIONS
# and PROMPT_SUGGESTION_MAX_CHARS in the frontend (core/chat-limits.ts).
MAX_PROMPT_SUGGESTIONS = 10
PROMPT_SUGGESTION_MAX_CHARS = 150
PromptSuggestion = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=PROMPT_SUGGESTION_MAX_CHARS
    ),
]
PromptSuggestions = Annotated[
    list[PromptSuggestion], Field(max_length=MAX_PROMPT_SUGGESTIONS)
]
# One list or question per interface language. A missing language (or an
# empty list) means none in that language: the chat shows nothing then.
LocalizedPromptSuggestions = dict[InterfaceLanguage, PromptSuggestions]
LocalizedOpeningQuestion = dict[InterfaceLanguage, OpeningQuestion]


class TextEntryContentResponse(BaseModel):
    id: UUID
    title: str
    content: str


class ChatbotFileInfo(BaseModel):
    """One library file linked to a chatbot, with its last ingestion attempt."""

    id: UUID
    filename: str
    size: int
    mime_type: str
    upload_date: datetime
    status: FileStatus
    # true for free-text entries, which are edited inline
    is_free_text: bool
    # from the latest job; null when the file was never part of one
    ingestion_state: JobFileState | None
    # short user-facing error; verbose detail is admin-only
    ingestion_error: str | None
    ingestion_error_code: JobFileErrorCode | None


class ChatbotFilesResponse(BaseModel):
    chatbot_id: UUID
    files: list[ChatbotFileInfo]


class JobProgressInfo(BaseModel):
    current: int
    total: int
    percentage: float
    message: str | None


class ChatbotJobFile(BaseModel):
    """Per-file progress of the latest job, as shown to the chatbot owner."""

    id: UUID
    external_file_id: str
    filename: str
    state: JobFileState
    error_message: str | None
    error_code: JobFileErrorCode | None
    created_at: datetime
    updated_at: datetime


class ChatbotJobStatusResponse(BaseModel):
    """Latest indexing job of a chatbot. Every field is null or empty when the
    chatbot never had one."""

    status: JobStatus | None
    # set while the job waits for Moodle metadata; the UI shows its own label
    phase: Literal["waiting_metadata"] | None
    progress: JobProgressInfo | None
    files: list[ChatbotJobFile]
    created_at: datetime | None
    started_at: datetime | None


class ChatbotCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    persona_type: ChatbotPersonaType = ChatbotPersonaType.ASSISTANT
    custom_persona: str | None = Field(
        default=None, max_length=settings.CHATBOT_PERSONA_MAX_CHARS
    )
    prompt_suggestions: LocalizedPromptSuggestions | None = None
    opening_question: LocalizedOpeningQuestion | None = None
    cite_sources: bool = True


class ChatbotUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    persona_type: ChatbotPersonaType | None = None
    custom_persona: str | None = Field(
        default=None, max_length=settings.CHATBOT_PERSONA_MAX_CHARS
    )
    password: str | None = None
    enabled: bool | None = None
    access_level: str | None = None
    api_enabled: bool | None = None
    prompt_suggestions: list[str] | None = None
    cite_sources: bool | None = None
    force_ocr: bool | None = None
    persist_session: bool | None = None
    pii_filter_enabled: bool | None = None
    # Chat-interface branding.
    accent_color: AccentColor | None = None
    header_color: AccentColor | None = None


class ChatbotAccessRequest(BaseModel):
    password: str | None = None


class ChatMessageIn(BaseModel):
    # The persona is the only system prompt; the RAG pipeline ignores client
    # system messages, so they are refused rather than dropped.
    role: Literal["user", "assistant"]
    content: str
    # Set on a user message once the user answered the PII confirmation, and
    # re-sent with it on every later turn so the choice keeps applying.
    pii_choice: PiiChoice | None = None


class ChatRequest(BaseModel):
    password: str | None = None
    messages: list[ChatMessageIn]
    # Opt-in for the owner/admin retrieved-chunks debug view. Only the editor's
    # preview window sets this; honored only when the caller is owner/admin.
    debug: bool = False


class ChatbotMoodleSourceLink(BaseModel):
    datasource_id: UUID = Field(
        description="A Moodle connection from the user's library"
    )
    course_ids: list[str] = Field(
        description="Complete list of course IDs selected on this connection "
        "(e.g., ['3', '5', '7']). An empty list unlinks the connection."
    )


class ReindexScheduleRequest(BaseModel):
    """Chatbot reindex schedule. Weekly needs day_of_week, monthly needs day_of_month."""

    enabled: bool = Field(
        description="Whether the schedule is active. When False, the other "
        "fields are ignored."
    )
    frequency: ReindexFrequency | None = Field(
        default=None,
        description="Cadence: 'weekly' or 'monthly'. Required when enabled.",
    )
    day_of_week: int | None = Field(
        default=None,
        ge=0,
        le=6,
        description="Day of the week, 0=Monday ... 6=Sunday (APScheduler convention). "
        "Required for weekly frequency.",
    )
    day_of_month: int | None = Field(
        default=None,
        ge=1,
        le=28,
        description="Day of the month (1-28, capped to avoid short-month edge "
        "cases). Required for monthly frequency.",
    )
    hour: int | None = Field(
        default=None,
        ge=0,
        le=23,
        description="Hour of the day in the server timezone (0-23).",
    )
    minute: int = Field(
        default=0,
        ge=0,
        le=59,
        description="Minute within the hour (0-59).",
    )


class ReindexScheduleResponse(BaseModel):
    chatbot_id: UUID
    enabled: bool
    frequency: ReindexFrequency | None = None
    day_of_week: int | None = None
    day_of_month: int | None = None
    hour: int | None = None
    minute: int = 0
