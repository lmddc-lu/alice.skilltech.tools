import uuid
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    ChatbotAccessLevel,
    ChatbotPersonaType,
    DataSourceSyncStatus,
    FileStatus,
    InterfaceLanguage,
    KnowledgeBaseStatus,
    ReindexFrequency,
    SourceType,
    SourceTypeName,
    SyncErrorCode,
)
from app.models.tables import (
    ChatbotBase,
    MoodleCourseChatbotMappingBase,
    MoodleIntegrationBase,
)


class KnowledgeBaseResponse(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    last_sync: datetime | None = None
    last_sync_error: str | None = None
    description: str | None = None
    user_id: uuid.UUID
    user_email: str
    datasources: list[str] = []


class MessageQuery(BaseModel):
    query: str
    source_doc_token: str


class StatelessChatRequest(BaseModel):
    messages: list[dict[str, str]]
    source_doc_token: str | None = None
    course_id: int


class ChatMessageResponse(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    created_at: datetime
    error: bool = False
    tokens_used: int | None = None
    processing_time: float | None = None
    model_config = ConfigDict(from_attributes=True)


class ChatSessionResponse(BaseModel):
    id: uuid.UUID
    title: str | None = None
    created_at: datetime
    last_message_at: datetime
    chatbot_id: uuid.UUID
    messages: list[ChatMessageResponse]


class UploadedFileResponse(BaseModel):
    id: uuid.UUID
    original_filename: str
    file_size: int
    mime_type: str
    tags: list[str]
    status: FileStatus
    upload_date: datetime
    processed_date: datetime | None = None
    extracted_text_length: int
    processing_error: str | None = None
    selection_key: str
    storage_path: str
    is_free_text: bool = False
    model_config = ConfigDict(from_attributes=True)


class FileUploadRequest(BaseModel):
    tags: list[str] = Field(default_factory=list, description="Tags for categorization")
    overwrite: bool = Field(default=False, description="Overwrite if file exists")


class FileUploadBatchRequest(BaseModel):
    file_ids: list[uuid.UUID]
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class FileSearchRequest(BaseModel):
    filename_pattern: str | None = None
    tags: list[str] = Field(default_factory=list)
    mime_types: list[str] = Field(default_factory=list)
    status: FileStatus | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    min_size: int | None = None
    max_size: int | None = None


class MoodleIntegrationResponse(MoodleIntegrationBase):
    id: uuid.UUID
    token: str
    created_at: datetime
    updated_at: datetime
    default_chatbot: ChatbotBase | None = None
    course_mappings_count: int = 0
    model_config = ConfigDict(from_attributes=True)  # type: ignore[assignment]


class MoodleCourseMappingResponse(MoodleCourseChatbotMappingBase):
    id: uuid.UUID
    moodle_integration_id: uuid.UUID
    created_at: datetime
    chatbot_name: str | None = None
    chatbot_description: str | None = None
    model_config = ConfigDict(from_attributes=True)  # type: ignore[assignment]


class ChatbotResponse(BaseModel):
    """One chatbot of the owner's chatbot list."""

    id: uuid.UUID
    name: str
    description: str | None
    updated_at: datetime
    status: KnowledgeBaseStatus
    persona_type: ChatbotPersonaType
    # custom avatar; null means the persona's bundled one
    avatar_url: str | None
    file_count: int
    course_count: int
    url_count: int


class ChatbotInfoResponse(BaseModel):
    """Public access requirements of a chatbot, read before asking for access."""

    id: uuid.UUID
    access_level: ChatbotAccessLevel
    enabled: bool
    status: KnowledgeBaseStatus
    # False until a source is linked: chat is refused, so the page says so
    # before anyone types
    has_content: bool
    # True when the current user owns the chatbot and can add its sources
    can_edit: bool


class ChatbotBranding(BaseModel):
    """Owner-chosen look of the chat interface. Each field is null when the
    built-in default applies."""

    avatar_url: str | None
    # #rrggbb hex
    accent_color: str | None
    # #rrggbb hex, the chat header background
    header_color: str | None
    header_logo_url: str | None


class PublicChatbotResponse(BaseModel):
    """What the chat page needs once access is granted."""

    id: uuid.UUID
    name: str
    description: str | None
    status: KnowledgeBaseStatus
    enabled: bool
    access_level: ChatbotAccessLevel
    persona_type: ChatbotPersonaType
    # per interface language; a missing language has none
    prompt_suggestions: dict[InterfaceLanguage, list[str]]
    opening_question: dict[InterfaceLanguage, str]
    persist_session: bool
    branding: ChatbotBranding


class FileParsedContent(BaseModel):
    """Indexed text of one file or page, reassembled from its chunks."""

    file_name: str
    total_chunks: int
    content: str


class ReindexSchedule(BaseModel):
    """Scheduled reindex of a chatbot. Weekly uses day_of_week, monthly day_of_month."""

    enabled: bool
    frequency: ReindexFrequency | None
    # 0=Monday ... 6=Sunday (APScheduler convention)
    day_of_week: int | None
    # 1-28, capped to avoid short-month edge cases
    day_of_month: int | None
    # hour of the day in SCHEDULER_TIMEZONE (Europe/Luxembourg by default)
    hour: int | None
    minute: int


class DetailedChatbotResponse(BaseModel):
    """Owner view of a chatbot, used by the edit page.

    Files, Moodle courses and web pages come from their own endpoints.
    """

    id: uuid.UUID
    name: str
    description: str | None
    persona_type: ChatbotPersonaType
    # The owner's own prompt, used only when persona_type is custom. Preset
    # prompts stay on the server.
    custom_persona: str | None
    updated_at: datetime
    enabled: bool
    access_level: ChatbotAccessLevel
    api_enabled: bool
    # Bearer token of the OpenAI-compatible completions endpoint
    api_token: str
    cite_sources: bool
    force_ocr: bool
    persist_session: bool
    pii_filter_enabled: bool
    status: KnowledgeBaseStatus
    # when the last sync completed: the chatbot answers with its Moodle
    # courses and web pages as fetched then. None until a sync completes
    last_sync: datetime | None
    # Outcome of the last sync: a failure reason when status is error, or
    # partial_failure on a ready chatbot whose last sync skipped some files
    last_sync_error: SyncErrorCode | None
    # the index was built under another configuration than the current one;
    # the owner's explicit update rebuilds it with the current one
    index_upgrade_available: bool
    chatbot_url: str
    # per interface language; a missing language has none
    prompt_suggestions: dict[InterfaceLanguage, list[str]]
    opening_question: dict[InterfaceLanguage, str]
    # kinds of the linked sources with a non-empty selection
    datasource_types: list[SourceTypeName]
    branding: ChatbotBranding
    reindex_schedule: ReindexSchedule
    chat_request_count: int


class MoodleCourseInfo(BaseModel):
    course_id: str
    course_name: str
    shortname: str | None = None
    description: str | None = None
    category: str | None = None
    course_url: str | None = None
    moodle_domain: str
    selection_key: str
    total_sections: int
    total_activities: int
    model_config = ConfigDict(from_attributes=True)


class ChatbotMoodleCourseInfo(MoodleCourseInfo):
    datasource_id: str
    datasource_name: str
    metadata_synced: bool
    last_metadata_sync: str | None = None
    total_files: int
    model_config = ConfigDict(from_attributes=True)


class ChatbotMoodleCoursesResponse(BaseModel):
    chatbot_id: str
    chatbot_name: str
    knowledge_base_id: str
    linked_moodle_datasources: list[str]
    linked_courses: list[ChatbotMoodleCourseInfo]
    available_courses: list[ChatbotMoodleCourseInfo]
    total_linked: int
    total_available: int
    total_courses: int
    message: str | None = None
    model_config = ConfigDict(from_attributes=True)


class MoodleCoursesListResponse(BaseModel):
    courses: list[MoodleCourseInfo]
    total_courses: int
    returned_courses: int
    has_more: bool
    model_config = ConfigDict(from_attributes=True)


class MoodleCourseFileDetail(BaseModel):
    id: str
    filename: str
    filesize: int = 0
    mimetype: str = ""
    selection_key: str = ""
    download_url: str = ""


class MoodleGlossaryEntryDetail(BaseModel):
    id: str
    concept: str = ""


class MoodleCourseActivityDetail(BaseModel):
    id: str
    name: str
    type: str = "unknown"
    description: str = ""
    files: list[MoodleCourseFileDetail] = []
    entries: list[MoodleGlossaryEntryDetail] = []
    has_indexed_content: bool = False


class MoodleCourseSectionDetail(BaseModel):
    id: str = ""
    name: str
    section_number: int = 0
    summary: str = ""
    activities: list[MoodleCourseActivityDetail] = []
    has_indexed_content: bool = False


class MoodleCourseStructureResponse(BaseModel):
    course_id: str
    course_name: str
    sections: list[MoodleCourseSectionDetail] = []


class MoodleConfigBase(BaseModel):
    datasource_id: UUID


class NextCloudConfigBase(BaseModel):
    datasource_id: UUID


class MoodleConfigCreate(BaseModel):
    domain: str | None = None
    token: str | None = None
    model_config = ConfigDict(from_attributes=True)


class NextCloudConfigCreate(BaseModel):
    url: str | None = None
    username: str | None = None
    password: str | None = None
    model_config = ConfigDict(from_attributes=True)


class MoodleConfig(MoodleConfigBase):
    domain: str
    token: str
    model_config = ConfigDict(from_attributes=True)


class NextCloudConfig(NextCloudConfigBase):
    id: UUID
    username: str
    password: str
    url: str
    model_config = ConfigDict(from_attributes=True)


class DatasourceRespBase(BaseModel):
    """Non-sensitive fields for a datasource response."""

    id: UUID
    name: str
    source_type: int
    owner_id: UUID
    last_sync: datetime | None = None
    sync_status: str = DataSourceSyncStatus.READY
    moodle_config: MoodleConfigBase | None = None
    nextcloud_config: NextCloudConfigBase | None = None
    model_config = ConfigDict(from_attributes=True)


class DataSourceCreate(BaseModel):
    name: str
    source_type: SourceType
    moodle_config: MoodleConfigCreate | None = None
    nextcloud_config: NextCloudConfigCreate | None = None
    model_config = ConfigDict(from_attributes=True)


class DataSourceBaseModel(BaseModel):
    name: str
    source_type: SourceType
    owner_id: UUID
    sync_status: str = DataSourceSyncStatus.READY
    last_sync: datetime | None = None
    last_sync_error: str | None = None


class DataSourceResp(BaseModel):
    id: UUID
    name: str
    source_type: int
    owner_id: UUID
    sync_status: str = DataSourceSyncStatus.READY
    last_sync: datetime | None = None
    last_sync_error: str | None = None
    moodle_config: MoodleConfig | None = None
    nextcloud_config: NextCloudConfig | None = None
    model_config = ConfigDict(from_attributes=True)


class SyncStatus(BaseModel):
    status: str
    last_sync: datetime | None = None
    last_sync_error: str | None = None
