"""Request/response models used only by the admin endpoints."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.enums import (
    ChatEndpoint,
    ChatErrorKind,
    IndexMigrationOutcome,
    IndexState,
)
from app.models.schemas import ReindexSchedule
from app.services.index_migration_service import MAX_KNOWLEDGE_BASES_PER_MIGRATION


class ChatbotRef(BaseModel):
    id: UUID
    name: str


class OwnerRef(BaseModel):
    id: UUID
    email: str
    name: str | None


class Bm25ParamsResponse(BaseModel):
    disable_stemmer: bool
    avg_len: float


class ManifestResponse(BaseModel):
    """The embedding/index config a collection was or should be built with."""

    schema_version: int
    embedding_model: str
    embedding_dim: int
    distance: str
    sparse_model: str | None
    sparse_bm25: Bm25ParamsResponse | None
    chunker_tokenizer: str
    chunker_max_tokens: int


class IndexStatusRowResponse(BaseModel):
    knowledge_base_id: UUID
    knowledge_base_name: str
    knowledge_base_status: str
    last_sync: datetime | None
    last_sync_error: str | None
    owner: OwnerRef | None
    chatbots: list[ChatbotRef]
    state: IndexState
    built: ManifestResponse | None
    active_job_id: UUID | None
    last_chat_at: datetime | None


class IndexStatusResponse(BaseModel):
    desired: ManifestResponse
    counts: dict[IndexState, int]
    active_ingestion_jobs: int
    max_per_migration: int
    rows: list[IndexStatusRowResponse]


class IndexMigrationRequest(BaseModel):
    knowledge_base_ids: list[UUID] = Field(
        min_length=1, max_length=MAX_KNOWLEDGE_BASES_PER_MIGRATION
    )


class IndexMigrationResultResponse(BaseModel):
    knowledge_base_id: UUID
    outcome: IndexMigrationOutcome
    error: str | None


class IndexMigrationResponse(BaseModel):
    results: list[IndexMigrationResultResponse]


class ErrorSummaryResponse(BaseModel):
    job_failures: int
    file_failures: int
    chat_errors: int
    file_failures_by_code: dict[str, int]
    chat_errors_by_kind: dict[ChatErrorKind, int]


class JobErrorResponse(BaseModel):
    job_id: UUID
    occurred_at: datetime
    job_type: str
    status: str
    error_message: str | None
    knowledge_base_id: UUID | None
    chatbot: ChatbotRef | None


class FileErrorResponse(BaseModel):
    id: UUID
    job_id: UUID
    occurred_at: datetime
    filename: str
    error_code: str | None
    error_message: str | None
    error_detail: str | None
    knowledge_base_id: UUID | None
    chatbot: ChatbotRef | None


class ChatErrorResponse(BaseModel):
    id: UUID
    occurred_at: datetime
    endpoint: ChatEndpoint
    error_kind: ChatErrorKind
    status_code: int | None
    exception_type: str
    message: str
    duration_ms: int
    chatbot: ChatbotRef | None


class ErrorsResponse(BaseModel):
    hours: int
    summary: ErrorSummaryResponse
    jobs: list[JobErrorResponse]
    files: list[FileErrorResponse]
    chats: list[ChatErrorResponse]


class ScheduledChatbotResponse(BaseModel):
    chatbot: ChatbotRef
    owner: OwnerRef
    schedule: ReindexSchedule
    chat_request_count: int
    last_chat_at: datetime | None
    # last sync of the chatbot's knowledge base, scheduled or manual
    last_sync: datetime | None
    # no chat request within the requested number of days
    inactive: bool


class ScheduledChatbotsResponse(BaseModel):
    inactive_days: int
    rows: list[ScheduledChatbotResponse]
