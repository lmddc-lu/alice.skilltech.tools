"""Request/response models used only by the library endpoints."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from app.models.enums import LibraryUploadErrorCode
from app.services.url_sources import UrlLimits


class LinkedChatbotInfo(BaseModel):
    id: UUID
    name: str


class LinkedChatbotsSync(BaseModel):
    """Chatbots synced after a library item they use was refreshed."""

    # chatbots whose sync started
    chatbots_syncing: list[LinkedChatbotInfo]
    # why the sync of the other linked chatbots could not start
    sync_errors: list[str]


class LibraryFileInfo(BaseModel):
    id: UUID
    filename: str
    size: int
    mime_type: str
    upload_date: datetime
    status: str
    is_free_text: bool
    knowledge_only: bool
    linked_chatbots: list[LinkedChatbotInfo]


class LibraryFilesResponse(BaseModel):
    files: list[LibraryFileInfo]
    total_files: int
    # the sum of the files' sizes may not exceed this
    storage_limit_bytes: int


class LibraryUploadFailure(BaseModel):
    filename: str
    error: str
    # set when the UI shows a translated message instead of ``error``
    error_code: LibraryUploadErrorCode | None


class LibraryUploadResponse(BaseModel):
    uploaded: list[LibraryFileInfo]
    failed: list[LibraryUploadFailure]


class LibraryTextEntryCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)


class LibraryTextEntryUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)


class LibraryFileKnowledgeOnlyUpdate(BaseModel):
    knowledge_only: bool


class LibraryFileRename(BaseModel):
    # the new name; the file keeps its extension
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ]


class LibraryTextEntryUpdateResponse(BaseModel):
    id: UUID
    title: str
    content: str
    # chatbots whose knowledge base was re-indexed to pick up the new content
    chatbots_reindexed: int
    reindex_errors: list[str]


class LibraryUrlPageInfo(BaseModel):
    """One fetched page of a library web page entry."""

    id: UUID
    url: str
    title: str | None
    failure_reason: str | None
    failure_detail: str | None
    content_type: str | None
    char_count: int
    excerpt: str | None
    last_fetched_at: datetime
    last_changed_at: datetime | None


class LibraryUrlPageContent(BaseModel):
    """Extracted markdown of one fetched page, as the chatbot reads it."""

    id: UUID
    url: str
    content: str


class LibraryUrlInfo(BaseModel):
    id: UUID
    url: str
    # scheme and trailing slash stripped, shown until a title is fetched
    display_name: str
    added_at: datetime
    linked_chatbots: list[LinkedChatbotInfo]
    crawl_depth: int
    max_pages: int
    # UrlFetchStatus value
    fetch_status: str
    # UrlPageFailureReason value when fetch_status is failed
    failure_reason: str | None
    failure_detail: str | None
    title: str | None
    last_fetched_at: datetime | None
    last_changed_at: datetime | None
    pages: list[LibraryUrlPageInfo]


class LibraryUrlsResponse(BaseModel):
    urls: list[LibraryUrlInfo]
    total_urls: int
    # page budget used by all entries, against limits.library_pages
    pages_used: int
    # the user's crawl caps and page budgets, larger for admins
    limits: UrlLimits
    # false when web pages are turned off on this server: nothing can be
    # added or fetched, the stored pages stay usable
    enabled: bool


class LibraryUrlsCreate(BaseModel):
    # count and length are checked against URL_ADD_MAX_URLS and
    # URL_MAX_LENGTH in the route, a too long address as a per-line refusal
    urls: list[str] = Field(min_length=1)
    crawl_depth: int = Field(
        description="0 fetches each page alone; above 0 also follows the "
        "same-site links below it, that many hops deep"
    )
    max_pages: int = Field(
        description="Page cap of each crawl; 1 when crawl_depth is 0"
    )


class LibraryUrlUpdate(BaseModel):
    crawl_depth: int = Field(
        description="0 fetches the page alone; above 0 also follows the "
        "same-site links below it, that many hops deep"
    )
    max_pages: int = Field(description="Page cap of the crawl; 1 when crawl_depth is 0")


class RejectedLibraryUrl(BaseModel):
    url: str
    # UrlRejectionReason value, shown translated
    reason: str
    # technical cause, in English
    detail: str


class LibraryUrlsCreateResponse(BaseModel):
    added: list[LibraryUrlInfo]
    rejected: list[RejectedLibraryUrl]


class MoodleConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    moodle_url: str = Field(min_length=1)
    token: str = Field(min_length=1)


class MoodleConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    token: str | None = Field(default=None, min_length=1)


class MoodleConnectionInfo(BaseModel):
    id: UUID
    name: str
    domain: str
    sync_status: str
    last_sync: datetime | None
    last_sync_error: str | None
    course_count: int
    linked_chatbots: list[LinkedChatbotInfo]


class MoodleConnectionsResponse(BaseModel):
    connections: list[MoodleConnectionInfo]
    total_connections: int


class MoodleConnectionCreateResponse(BaseModel):
    connection: MoodleConnectionInfo
    # course metadata sync starts in the background; False means the sync
    # job could not be published and must be retried via the sync endpoint
    sync_started: bool
    sync_error: str | None


class LibraryCourseInfo(BaseModel):
    course_id: str
    course_name: str
    selection_key: str
    total_sections: int
    total_activities: int
    total_files: int
    metadata_synced: bool
    last_metadata_sync: str | None


class LibraryCoursesResponse(BaseModel):
    datasource_id: UUID
    courses: list[LibraryCourseInfo]
    total_courses: int
