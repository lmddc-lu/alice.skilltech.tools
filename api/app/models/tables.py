import uuid
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import ConfigDict
from sqlalchemy import UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel

from app.models.enums import (
    ChatbotAccessLevel,
    ChatbotPersonaType,
    CourseSyncState,
    DataSourceSyncStatus,
    FileStatus,
    JobFileState,
    JobStatus,
    KnowledgeBaseStatus,
    OpeningQuestionSource,
    RoomSummaryStatus,
    SessionRoomStatus,
    SupervisedSessionStatus,
    UrlFetchStatus,
    UserRole,
)


class UserBase(SQLModel):
    email: str = Field(unique=True, max_length=255)
    is_active: bool = Field(default=True)
    role: str = Field(default=UserRole.USER)
    name: str | None = Field(default=None, max_length=255)


class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    provider_id: str = Field(default="")
    knowledge_bases: list["KnowledgeBase"] = Relationship(back_populates="user")
    chat_sessions: list["ChatSession"] = Relationship(back_populates="user")
    datasources: list["DataSource"] = Relationship(back_populates="owner")


class KnowledgeBaseDatasourceLink(SQLModel, table=True):
    knowledge_base_id: uuid.UUID = Field(
        foreign_key="knowledgebase.id", primary_key=True
    )
    datasource_id: uuid.UUID = Field(foreign_key="datasource.id", primary_key=True)
    selection: str = Field(default="")


class DataSourceBase(SQLModel):
    name: str
    source_type: int
    sync_status: str = DataSourceSyncStatus.READY
    last_sync: datetime | None = None
    last_sync_error: str | None = None


class DataSource(DataSourceBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    owner_id: uuid.UUID = Field(foreign_key="user.id")

    owner: User = Relationship(back_populates="datasources")
    knowledge_bases: list["KnowledgeBase"] = Relationship(
        back_populates="datasources", link_model=KnowledgeBaseDatasourceLink
    )
    moodle_config: "MoodleDataSourceConfig" = Relationship(back_populates="datasource")
    nextcloud_config: "NextCloudDataSourceConfig" = Relationship(
        back_populates="datasource"
    )
    uploaded_files: list["UploadedFile"] = Relationship(back_populates="datasource")
    library_urls: list["LibraryUrl"] = Relationship(back_populates="datasource")


class MoodleDataSourceConfig(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    datasource_id: uuid.UUID = Field(foreign_key="datasource.id", unique=True)
    domain: str
    token: str

    datasource: DataSource = Relationship(back_populates="moodle_config")
    moodle_courses: list["MoodleCourse"] = Relationship(
        back_populates="datasource_config",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class MoodleCourse(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    datasource_config_id: uuid.UUID = Field(foreign_key="moodledatasourceconfig.id")
    moodle_course_id: str = Field(index=True)
    moodle_course_name: str
    moodle_course_files: str

    metadata_last_sync: datetime | None = None
    metadata_version: str | None = None
    content_last_sync: datetime | None = None
    content_sync_status: str = Field(default=CourseSyncState.NOT_SYNCED)
    content_sync_error: str | None = None

    sections_downloaded: int = Field(default=0)
    activities_downloaded: int = Field(default=0)
    total_sections: int = Field(default=0)
    total_activities: int = Field(default=0)

    datasource_config: MoodleDataSourceConfig = Relationship(
        back_populates="moodle_courses"
    )
    model_config = ConfigDict(  # type: ignore[assignment,typeddict-unknown-key]
        table=True,
        sa_table_args=(UniqueConstraint("datasource_config_id", "moodle_course_id"),),
    )


class UploadedFile(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    datasource_id: uuid.UUID = Field(foreign_key="datasource.id")

    original_filename: str
    stored_filename: str
    file_size: int
    mime_type: str
    file_hash: str
    storage_path: str = Field(default="")

    tags: str = Field(default="")

    # true when this row is free-text the user typed in the manage-files
    # dialog rather than an actual upload. drives inline edit on the frontend.
    is_free_text: bool = Field(default=False)

    # true when chatbots may answer from this file but never cite it, and end
    # users can never preview or download it.
    knowledge_only: bool = Field(default=False)

    status: FileStatus = Field(default=FileStatus.UPLOADING)
    upload_date: datetime = Field(default_factory=lambda: datetime.now(UTC))
    processed_date: datetime | None = None

    extracted_text_length: int = Field(default=0)
    processing_error: str | None = None

    datasource: DataSource = Relationship(back_populates="uploaded_files")


class LibraryUrl(SQLModel, table=True):
    """One web page in a user's library, held by their URL pool datasource.

    A single page or a crawl of the same-site pages below the address;
    chatbots select it by id, and each fetched page is a LibraryUrlPage.
    Fetch state is written from the worker's fetch reports
    (app.services.url_sources.apply_fetch_report).
    """

    __table_args__ = (UniqueConstraint("datasource_id", "url", name="uq_libraryurl"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    datasource_id: uuid.UUID = Field(foreign_key="datasource.id")

    url: str
    added_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    # 0 fetches the page alone; 1 or 2 also follows the same-site links
    # below it, that many hops deep
    crawl_depth: int = Field(default=0)
    # page budget of a crawl, 1 for a single page
    max_pages: int = Field(default=1)

    fetch_status: str = Field(default=UrlFetchStatus.PENDING)
    # UrlPageFailureReason value when fetch_status is failed
    failure_reason: str | None = None
    failure_detail: str | None = None
    # title of the start page from the last successful fetch
    title: str | None = None
    # when a fetch last succeeded; a failed fetch leaves it unchanged
    last_fetched_at: datetime | None = None
    # when the set of pages or the content of one of them last moved
    last_changed_at: datetime | None = None

    datasource: DataSource = Relationship(back_populates="library_urls")
    pages: list["LibraryUrlPage"] = Relationship(
        back_populates="library_url",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class LibraryUrlPage(SQLModel, table=True):
    """One fetched page of a library web page entry.

    A single-page entry has one row, a crawl one per page it reached,
    usable or not. Rows are replaced by each fetch report from the worker
    (app.services.url_sources.apply_fetch_report). ``file_id`` is the id
    the page's chunks carry in the vector index, derived by the worker
    from the entry id and the page address.
    """

    __table_args__ = (
        UniqueConstraint("library_url_id", "url", name="uq_libraryurlpage_url"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    library_url_id: uuid.UUID = Field(
        foreign_key="libraryurl.id", ondelete="CASCADE", index=True
    )
    url: str
    file_id: str
    title: str | None = None
    # UrlPageFailureReason value when the page could not be used
    failure_reason: str | None = None
    failure_detail: str | None = None
    # Content-Type Firecrawl reported for a usable page (text/html,
    # application/pdf); None for a failed page or one fetched before it
    # was recorded
    content_type: str | None = None
    char_count: int = Field(default=0)
    # start of the extracted text, shown as a preview before linking
    excerpt: str | None = None
    content_hash: str | None = None
    last_fetched_at: datetime
    last_changed_at: datetime | None = None

    library_url: LibraryUrl = Relationship(back_populates="pages")


class NextCloudDataSourceConfig(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    datasource_id: uuid.UUID = Field(foreign_key="datasource.id", unique=True)
    url: str
    username: str
    password: str

    datasource: DataSource = Relationship(back_populates="nextcloud_config")


class KnowledgeBaseBase(SQLModel):
    name: str
    description: str | None = None
    status: str = KnowledgeBaseStatus.READY
    last_sync: datetime | None = None
    last_sync_error: str | None = None


class KnowledgeBase(KnowledgeBaseBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id")
    user: User = Relationship(back_populates="knowledge_bases")
    datasources: list[DataSource] = Relationship(
        back_populates="knowledge_bases", link_model=KnowledgeBaseDatasourceLink
    )
    chatbots: list["Chatbot"] = Relationship(back_populates="knowledge_base")

    # JSON; the embedding/index config the Qdrant collection was last built
    # with. Compared against the desired config to detect index drift before
    # querying. See app.services.index_manifest.
    index_manifest: str | None = Field(default=None)


class ChatbotFields(SQLModel):
    """Every chatbot setting except its knowledge base, so a chatbot can be
    described before its knowledge base exists."""

    name: str
    description: str | None = None
    access_level: str = Field(default=ChatbotAccessLevel.PRIVATE)
    persona_type: str = Field(default=ChatbotPersonaType.ASSISTANT)
    # The owner's own system prompt. Used only when persona_type is custom;
    # kept for the other types so switching back to custom restores it.
    custom_persona: str | None = None
    # JSON object of starter questions per interface language
    # (chatbot_service.parse_prompt_suggestions)
    prompt_suggestions: str | None = None
    # JSON object of the first message of every conversation per interface
    # language (chatbot_service.parse_opening_question), shown as the chatbot's
    # own turn and kept in the LLM history so the answer to it has context.
    opening_question: str | None = None
    cite_sources: bool = Field(default=True)
    force_ocr: bool = Field(default=False)
    persist_session: bool = Field(default=False)
    pii_filter_enabled: bool = Field(default=False)
    avatar_storage_path: str | None = Field(default=None, max_length=1024)

    # Chat-interface branding, editable by the chatbot owner.
    # Accent colour is ``#rrggbb`` hex; NULL means "use the built-in default".
    accent_color: str | None = Field(default=None, max_length=7)
    # Chat header background, ``#rrggbb`` hex; NULL means the dark default.
    header_color: str | None = Field(default=None, max_length=7)
    header_logo_storage_path: str | None = Field(default=None, max_length=1024)

    # scheduled reindex. frequency is a ReindexFrequency value.
    # weekly uses day_of_week (0=Mon..6=Sun, APScheduler convention).
    # monthly uses day_of_month (1..28, capped to avoid short months).
    reindex_schedule_enabled: bool = Field(default=False)
    reindex_schedule_frequency: str | None = Field(default=None)
    reindex_schedule_day_of_week: int | None = Field(default=None)
    reindex_schedule_day_of_month: int | None = Field(default=None)
    reindex_schedule_hour: int | None = Field(default=None)
    reindex_schedule_minute: int = Field(default=0)


class ChatbotBase(ChatbotFields):
    knowledge_base_id: uuid.UUID = Field(foreign_key="knowledgebase.id")


class Chatbot(ChatbotBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    owner_id: uuid.UUID = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    password_hash: str | None = Field(default=None)
    enabled: bool = Field(default_factory=lambda: True)
    token: str = Field(default_factory=lambda: str(uuid.uuid4()).replace("-", ""))
    api_enabled: bool = Field(default=False)
    chat_request_count: int = Field(default=0)
    last_chat_request_at: datetime | None = Field(default=None)
    # Place on the owner's dashboard, lowest first. Not unique: ties are
    # ordered newest first.
    position: int = Field(default=0)

    knowledge_base: KnowledgeBase = Relationship(back_populates="chatbots")
    chat_sessions: list["ChatSession"] = Relationship(back_populates="chatbot")
    owner: User = Relationship()


class OAuthSession(SQLModel, table=True):
    """OAuth session tracking for OIDC."""

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    user_id: UUID | None = Field(default=None, foreign_key="user.id")
    provider: str = Field(default="oidc")

    # CSRF protection
    state: str = Field(unique=True)
    nonce: str | None = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None

    provider_user_id: str | None = None
    email: str | None = None
    name: str | None = None


class MoodleIntegrationBase(SQLModel):
    name: str = Field(
        max_length=255, description="Display name for this Moodle instance"
    )
    moodle_url: str = Field(description="The Moodle instance URL")
    default_chatbot_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="chatbot.id",
        description="Default chatbot to use when no course mapping exists",
    )
    is_active: bool = Field(
        default=True, description="Whether this integration is active"
    )


class MoodleIntegration(MoodleIntegrationBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    token: str = Field(
        unique=True,
        default_factory=lambda: str(uuid.uuid4()).replace("-", ""),
        description="Authentication token for this Moodle instance",
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    default_chatbot: Chatbot | None = Relationship()
    course_mappings: list["MoodleCourseChatbotMapping"] = Relationship(
        back_populates="moodle_integration",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class MoodleCourseChatbotMappingBase(SQLModel):
    course_id: str = Field(description="The Moodle course ID")
    chatbot_id: uuid.UUID = Field(description="The chatbot to use for this course")


class MoodleCourseChatbotMapping(MoodleCourseChatbotMappingBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    moodle_integration_id: uuid.UUID = Field(foreign_key="moodleintegration.id")
    course_id: str = Field()  # external id, no FK
    chatbot_id: uuid.UUID = Field(foreign_key="chatbot.id")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    moodle_integration: MoodleIntegration = Relationship(
        back_populates="course_mappings"
    )
    chatbot: Chatbot = Relationship()
    model_config = ConfigDict(  # type: ignore[assignment,typeddict-unknown-key]
        table=True,
        sa_table_args=(UniqueConstraint("moodle_integration_id", "course_id"),),
    )


class ChatSessionBase(SQLModel):
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_message_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    title: str | None = None


class ChatSession(ChatSessionBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    chatbot_id: uuid.UUID = Field(foreign_key="chatbot.id")
    user_id: uuid.UUID = Field(foreign_key="user.id")

    chatbot: Chatbot = Relationship(back_populates="chat_sessions")
    user: User = Relationship(back_populates="chat_sessions")
    messages: list["ChatMessage"] = Relationship(
        back_populates="chat_session",
        sa_relationship_kwargs={"order_by": "ChatMessage.created_at"},
    )


class ChatMessageBase(SQLModel):
    role: str = Field(index=True)
    content: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    tokens_used: int | None = None
    processing_time: float | None = None
    error: bool = Field(default=False)


class ChatMessage(ChatMessageBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    chat_session_id: uuid.UUID = Field(foreign_key="chatsession.id")

    chat_session: ChatSession = Relationship(back_populates="messages")


class Job(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)

    job_type: str = Field(index=True)  # JobType value
    status: str = Field(default=JobStatus.PENDING, index=True)

    user_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    datasource_id: uuid.UUID | None = Field(default=None, index=True)
    knowledge_base_id: uuid.UUID | None = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    # last progress update (per-file or aggregate). drives stale-job
    # detection independently of started_at.
    progress_updated_at: datetime | None = None

    # denormalized counters from JobFile rows for fast status reads
    progress_current: int = Field(default=0)
    progress_total: int = Field(default=0)
    progress_message: str | None = None

    result_summary: str | None = None  # JSON
    error_message: str | None = None
    error_details: str | None = None  # full traceback

    input_params: str | None = None  # JSON


class JobFile(SQLModel, table=True):
    """Per-file progress record for a Job."""

    __table_args__ = (
        UniqueConstraint("job_id", "external_file_id", name="uq_jobfile_job_extid"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    job_id: uuid.UUID = Field(foreign_key="job.id", index=True)

    external_file_id: str = Field(index=True)
    filename: str
    state: str = Field(default=JobFileState.PENDING.value, index=True)
    error_message: str | None = None
    # verbose technical detail (e.g. Docling/converter error). not shown in
    # user-facing UI, admin job detail surfaces it for triage.
    error_detail: str | None = None
    # JobFileErrorCode value, NULL when unclassified
    error_code: str | None = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class JobEvent(SQLModel, table=True):
    """Audit log for job state changes."""

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    job_id: uuid.UUID = Field(foreign_key="job.id", index=True)

    event_type: str  # status_change, progress_update, error
    old_status: str | None = None
    new_status: str | None = None
    message: str | None = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SupervisedSession(SQLModel, table=True):
    """A teacher-supervised, time-boxed run of one chatbot with a class.

    Students join anonymously through rooms (see SessionRoom); the teacher
    watches every room live. The session ends at ``ends_at`` at the latest.

    ``access_code`` is set in OPEN mode only: the code students type on the
    join page, with a pseudonym, to be given a free room. It is a classroom
    code, not a user credential: it is short lived, printed on the hand-out
    and only ever returned to the owner or an admin, so it is stored in
    plaintext to stay printable. Access codes are unique across sessions and
    rooms, since one join page resolves them all. Chatbot passwords are
    unrelated and stay hashed.

    ``chatbot_id`` is nullable with SET NULL so past sessions and their
    summaries stay reviewable after the chatbot is deleted; ``chatbot_name``
    keeps the name for display.
    """

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    owner_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    chatbot_id: uuid.UUID | None = Field(
        default=None, foreign_key="chatbot.id", ondelete="SET NULL", index=True
    )
    chatbot_name: str = Field(max_length=255)
    title: str = Field(max_length=200)
    # SessionIdentificationMode value
    identification_mode: str
    # InterfaceLanguage value, the language the room summaries are written in
    language: str
    status: str = Field(default=SupervisedSessionStatus.ACTIVE, index=True)
    access_code: str | None = Field(
        default=None, unique=True, index=True, max_length=64
    )
    # Welcome settings, editable while the session runs. NULL
    # prompt_suggestions means the chatbot's own; otherwise a JSON object of
    # per-language lists written for this session (possibly empty).
    prompt_suggestions: str | None = None
    # OpeningQuestionSource value; opening_question holds the JSON object of
    # per-language questions only when the source is SESSION
    opening_question_source: str = Field(default=OpeningQuestionSource.CHATBOT)
    opening_question: str | None = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    ends_at: datetime = Field(index=True)
    ended_at: datetime | None = None

    rooms: list["SessionRoom"] = Relationship(
        back_populates="session",
        sa_relationship_kwargs={
            "order_by": "SessionRoom.position",
            "cascade": "all, delete-orphan",
        },
    )


class SessionRoom(SQLModel, table=True):
    """One conversation inside a supervised session: one student or one group
    on one device.

    ``join_code`` is the room's handle in its page URL and API paths. Students
    reach it through the join page and never type it, and it is never
    rotated. Revoking a device clears ``binding_nonce``, which is embedded in
    the room cookie: the old cookie stops working and the room can be entered
    again. ``binding_nonce`` NULL means no device holds the room.

    ``access_code`` is set in NAMED mode only: the code that leads a student
    straight to this room. It follows the same plaintext and uniqueness rules
    as SupervisedSession.access_code.

    Counters (``next_seq``, ``message_count``, ``flag_count``,
    ``max_flag_severity``, ``last_activity_at``) are denormalised for the live
    dashboard. Messages are deleted once the summary is stored
    (``transcript_deleted_at``); flags survive because they carry no personal
    data.
    """

    __table_args__ = (
        UniqueConstraint("session_id", "position", name="uq_sessionroom_position"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    session_id: uuid.UUID = Field(
        foreign_key="supervisedsession.id", ondelete="CASCADE", index=True
    )
    position: int
    # preset name in NAMED mode; the student's pseudonym in OPEN mode, NULL
    # until they join
    name: str | None = Field(default=None, max_length=40)
    join_code: str = Field(unique=True, index=True, max_length=16)
    access_code: str | None = Field(
        default=None, unique=True, index=True, max_length=64
    )
    status: str = Field(default=SessionRoomStatus.OPEN)

    binding_nonce: str | None = Field(default=None, max_length=64)
    bound_at: datetime | None = None

    next_seq: int = Field(default=0)
    message_count: int = Field(default=0)
    last_activity_at: datetime | None = None
    flag_count: int = Field(default=0)
    # FlagSeverity value of the most severe undismissed flag, NULL when none
    max_flag_severity: str | None = None
    closed_at: datetime | None = None

    summary_status: str = Field(default=RoomSummaryStatus.NONE)
    # JSON RoomSummary (summary_service); NULL when there was nothing to
    # summarise or generation failed
    summary: str | None = None
    # RoomSummaryErrorCode value when summary_status is failed
    summary_error_code: str | None = None
    summary_attempts: int = Field(default=0)
    summary_generated_at: datetime | None = None
    transcript_deleted_at: datetime | None = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    session: SupervisedSession = Relationship(back_populates="rooms")


class RoomMessage(SQLModel, table=True):
    """One transcript line of a room.

    ``content`` is stored after PII redaction, so it only ever contains
    ``[TYPE_N]`` placeholders where personal data was typed. ``seq`` is the
    per-room ordering and the cursor clients use to resync after a reconnect.
    """

    __table_args__ = (
        UniqueConstraint("room_id", "seq", name="uq_roommessage_room_seq"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    room_id: uuid.UUID = Field(
        foreign_key="sessionroom.id", ondelete="CASCADE", index=True
    )
    seq: int
    # RoomMessageRole value
    role: str
    content: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RoomFlag(SQLModel, table=True):
    """A detector hit on one student message.

    ``details`` is a JSON list of ``{"type": ..., "score": ..., "masked": ...}``
    entries: entity types, confidences and whether each was masked, never the
    detected text, so a flag can outlive the transcript. ``message_id`` becomes NULL when the transcript is
    deleted.
    """

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    room_id: uuid.UUID = Field(
        foreign_key="sessionroom.id", ondelete="CASCADE", index=True
    )
    message_id: uuid.UUID | None = Field(
        default=None, foreign_key="roommessage.id", ondelete="SET NULL"
    )
    # FlagCategory value
    category: str
    # FlagSeverity value
    severity: str
    detector: str = Field(max_length=64)
    details: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    dismissed_at: datetime | None = None


class ChatCompletionError(SQLModel, table=True):
    """A chat completion that failed after the request was accepted.

    Metadata only: the conversation is never stored. ``message`` is the
    exception text, capped in length; it can carry an upstream error body.
    """

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), index=True)
    chatbot_id: uuid.UUID = Field(
        foreign_key="chatbot.id", ondelete="CASCADE", index=True
    )
    # ChatEndpoint value
    endpoint: str
    # ChatErrorKind value
    error_kind: str
    status_code: int | None = None
    exception_type: str = Field(max_length=128)
    message: str
    duration_ms: int
