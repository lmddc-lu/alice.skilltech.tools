from enum import IntEnum, StrEnum


class SourceType(IntEnum):
    MOODLE = 1
    NEXTCLOUD = 2
    FILE = 3
    URL = 4


class SourceTypeName(StrEnum):
    """Name of a SourceType, as the API reports the kinds of linked sources."""

    MOODLE = SourceType.MOODLE.name
    NEXTCLOUD = SourceType.NEXTCLOUD.name
    FILE = SourceType.FILE.name
    URL = SourceType.URL.name


class CourseSyncState(StrEnum):
    NOT_SYNCED = "not_synced"
    METADATA_SYNCED = "metadata_synced"
    CONTENT_SYNCING = "content_syncing"
    CONTENT_SYNCED = "content_synced"
    ERROR = "error"
    OUTDATED = "outdated"


class CourseSyncOutcome(StrEnum):
    """Result of one Moodle course in a content sync or ingestion, sent by
    the worker in ``course_results``. Mirrored by CourseSyncOutcome in
    sync/worker/src/core/source_adapter.py."""

    # the course cache was (re)built from the Moodle export
    DOWNLOADED = "downloaded"
    # the cache already matched the export
    UNCHANGED = "unchanged"
    FAILED = "failed"
    # the course is no longer in the Moodle export
    ABSENT = "absent"


class FileStatus(StrEnum):
    UPLOADING = "uploading"
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    PROCESSED = "processed"
    ERROR = "error"


class UserRole(StrEnum):
    ADMIN = "admin"
    USER = "user"
    VIEWER = "viewer"


class ChatbotAccessLevel(StrEnum):
    PUBLIC = "public"
    PASSWORD = "password"  # requires password
    PRIVATE = "private"  # owner only


class ChatbotPersonaType(StrEnum):
    ASSISTANT = "assistant"
    TEACHER = "teacher"
    STUDYCOMPANION = "studycompanion"
    CUSTOM = "custom"


class KnowledgeBaseStatus(StrEnum):
    READY = "ready"
    PROCESSING = "processing"
    ERROR = "error"


class DataSourceSyncStatus(StrEnum):
    READY = "ready"
    PROCESSING = "processing"
    ERROR = "error"


class UrlFetchStatus(StrEnum):
    """Fetch state of one library web page (a single page or a crawl)."""

    # added, never fetched
    PENDING = "pending"
    # a fetch job is on its way to the worker or running there
    FETCHING = "fetching"
    # the last fetch produced at least one usable page
    READY = "ready"
    # the last fetch produced no usable page; stored pages, if any, are kept
    FAILED = "failed"


class UrlPageFailureReason(StrEnum):
    """Why a web page could not be used. Values are the wire protocol.

    Mirrored by PageFailureReason in sync/worker/src/core/firecrawl_client.py.
    """

    UNREACHABLE = "unreachable"
    NOT_FOUND = "not_found"
    # also covers most sign-in walls: the page fetcher reports a 401 the
    # same way as an anti-bot refusal
    BLOCKED = "blocked"
    LOGIN_REQUIRED = "login_required"
    NOTHING_EXTRACTABLE = "nothing_extractable"
    UNSUPPORTED_CONTENT = "unsupported_content"
    FETCH_FAILED = "fetch_failed"
    # the page fetcher itself could not be reached; the page is not at fault
    FETCHER_UNAVAILABLE = "fetcher_unavailable"


class UrlRejectionReason(StrEnum):
    """Why a pasted web page address was not added to the library.

    Returned per line so the frontend shows a translated reason.
    """

    # empty, malformed, or without a hostname
    INVALID_URL = "invalid_url"
    # longer than URL_MAX_LENGTH
    TOO_LONG = "too_long"
    # carries a user name or password (https://user:pass@host)
    HAS_CREDENTIALS = "has_credentials"
    NOT_HTTPS = "not_https"
    # the hostname does not exist or DNS did not answer
    UNRESOLVABLE = "unresolvable"
    # a literal IP or a name resolving to a private/reserved address
    PRIVATE_ADDRESS = "private_address"
    DUPLICATE = "duplicate"
    # the library page budget has no room for this entry
    LIBRARY_FULL = "library_full"


class ReindexFrequency(StrEnum):
    """Cadence options for a chatbot's scheduled reindex.

    Monthly is capped at day 28 to avoid month-length edge cases.
    """

    WEEKLY = "weekly"
    MONTHLY = "monthly"


class JobType(StrEnum):
    METADATA_SYNC = "metadata_sync"
    CONTENT_SYNC = "content_sync"
    INGESTION = "ingestion"
    # chatbot archive export; has no knowledge_base_id, the chatbot id is in
    # input_params
    EXPORT = "export"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STALLED = "stalled"


class JobFileState(StrEnum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    INGESTING = "ingesting"
    INGESTED = "ingested"
    SKIPPED = "skipped"
    FAILED = "failed"


class JobFileErrorCode(StrEnum):
    """Stable machine-readable failure reason.

    Lets the UI pick a translated message without string-matching on
    ``error_message``. NULL when the worker can't classify the failure,
    UI falls back to ``error_message``. Codes are stage-specific so a
    failed file tells you where in the pipeline it died.

    Mirrored by JobFileErrorCode in sync/worker/src/worker.py; values are
    the wire protocol.
    """

    # ingestion succeeded but produced zero chunks (image-only PDF without
    # OCR, scanned page, empty doc)
    EMPTY_CONTENT = "empty_content"
    # worker could not fetch the file from object storage
    DOWNLOAD_FAILED = "download_failed"
    # H5P/SCORM/cmi5 preprocessing failed or produced no output
    PROCESSOR_FAILED = "processor_failed"
    # rag-pipeline reported failure or the call raised
    INGESTION_FAILED = "ingestion_failed"
    # rag-pipeline went stale, exceeded the absolute time budget, or docling
    # did not finish converting the file in time
    INGESTION_TIMEOUT = "ingestion_timeout"
    # a format the pipeline cannot read (video, svg, a zip that is not a
    # SCORM/cmi5/H5P package); never sent to the rag-pipeline
    UNSUPPORTED_FORMAT = "unsupported_format"


class LibraryUploadErrorCode(StrEnum):
    """Machine-readable reason a library upload was refused, so the UI can
    show a translated message. Uploads refused without a code show the
    English error as is."""

    # a .zip without imsmanifest.xml (SCORM), cmi5.xml (cmi5) or h5p.json
    # (H5P) at its root
    NOT_COURSE_PACKAGE = "not_course_package"
    # the file would take the user's library past LIBRARY_STORAGE_LIMIT_BYTES
    STORAGE_LIMIT_REACHED = "storage_limit_reached"


class ExportErrorCode(StrEnum):
    """Reason the worker gives for a failed chatbot export. Also in the
    vendored chatbot_archive_format.py."""

    # a selected course has no course manifest in the sync cache
    MISSING_COURSE_CACHE = "missing_course_cache"
    # object storage or local disk failed
    STORAGE_ERROR = "storage_error"
    UNEXPECTED = "unexpected"


class ArchiveErrorCode(StrEnum):
    """``code`` of a chatbot export or import refusal, so the UI can show a
    translated message."""

    EXPORT_ALREADY_RUNNING = "export_already_running"
    COURSES_NEVER_SYNCED = "courses_never_synced"
    EXPORT_NOT_READY = "export_not_ready"
    ARCHIVE_DELETED = "archive_deleted"
    ARCHIVE_TOO_LARGE = "archive_too_large"
    EXPORT_PUBLISH_FAILED = "export_publish_failed"


class ExportBlockReason(StrEnum):
    """Why a selected Moodle course blocks a chatbot export."""

    # the course has no MoodleCourse row: it left the Moodle export
    NOT_IN_MOODLE = "not_in_moodle"
    # the course has never synced successfully, so it has no cache
    NEVER_SYNCED = "never_synced"


class ImportProblemReason(StrEnum):
    """Reason of one problem in a refused chatbot archive import."""

    # archive problems: the first one found is reported alone
    NOT_A_ZIP = "not_a_zip"
    TOO_MANY_ENTRIES = "too_many_entries"
    UNPACKED_TOO_LARGE = "unpacked_too_large"
    UNSAFE_PATH = "unsafe_path"
    DUPLICATE_ENTRY = "duplicate_entry"
    MISSING_MANIFEST = "missing_manifest"
    INVALID_MANIFEST = "invalid_manifest"
    UNSUPPORTED_FORMAT = "unsupported_format"
    NEWER_SCHEMA_VERSION = "newer_schema_version"
    # item problems: every one found is reported
    INVALID_FIELD = "invalid_field"
    MISSING_MEMBER = "missing_member"
    UNSUPPORTED_TYPE = "unsupported_type"
    FILE_TOO_LARGE = "file_too_large"
    NOT_A_COURSE_PACKAGE = "not_a_course_package"
    INVALID_IMAGE = "invalid_image"
    IMAGE_TOO_LARGE = "image_too_large"
    INVALID_URL = "invalid_url"
    INVALID_CRAWL_SETTINGS = "invalid_crawl_settings"
    PAGE_BUDGET_EXCEEDED = "page_budget_exceeded"
    STORAGE_LIMIT_EXCEEDED = "storage_limit_exceeded"
    # the archive has web pages and this server has them turned off
    URLS_DISABLED = "urls_disabled"


class ImportScheduleOutcome(StrEnum):
    """What a chatbot import did with the archive's reindex schedule."""

    IMPORTED = "imported"
    # the new chatbot has no web pages to refresh, so the schedule is unused
    DROPPED_NO_URL_SOURCES = "dropped_no_url_sources"
    # the archive has no schedule
    NONE = "none"


class LibraryFileProblem(StrEnum):
    """Library rule a file breaks, by name and size alone. Same values as
    the matching archive import problem reasons."""

    UNSUPPORTED_TYPE = "unsupported_type"
    FILE_TOO_LARGE = "file_too_large"


class SyncErrorCode(StrEnum):
    """Stable machine-readable reason a knowledge base or datasource sync
    failed.

    Stored in ``last_sync_error`` in place of free text so the UI can render a
    translated, user-friendly message keyed on the code. Technical detail stays
    in the logs and on ``Job.error_message`` for operators. The frontend falls
    back to a generic message for unknown or legacy (pre-code) values.
    """

    # job stopped making progress, timed out, or was orphaned by an API restart
    STALLED = "stalled"
    # cancelled by the user
    CANCELLED = "cancelled"
    # sync/indexing failed before or during processing
    FAILED = "failed"
    # completed, but some files could not be processed
    PARTIAL_FAILURE = "partial_failure"
    # Moodle refused a file download: "Can download files" is off on the
    # Content Export Service. Sent by the worker as sync_error_code, mirrored
    # by SYNC_ERROR_MOODLE_DOWNLOAD_DENIED in sync/worker/src/worker.py
    MOODLE_DOWNLOAD_DENIED = "moodle_download_denied"


# terminal states for progress tallies
JOB_FILE_DONE_STATES = frozenset(
    {JobFileState.INGESTED.value, JobFileState.SKIPPED.value, JobFileState.FAILED.value}
)


class SessionIdentificationMode(StrEnum):
    """How students in a supervised session are identified.

    NAMED: the teacher pre-names every room (one per student or group) and
    each room has its own access code, which leads straight to it.
    OPEN: the session has one access code; a student types it with a
    pseudonym and is given a free room.
    """

    NAMED = "named"
    OPEN = "open"


class InterfaceLanguage(StrEnum):
    """A frontend locale.

    Keys the per-language prompt suggestions and opening questions, and is
    the language a supervised session's room summaries are written in
    (stored per session because the API has no locale plumbing of its own).
    """

    FR = "fr"
    DE = "de"
    EN = "en"
    LB = "lb"


class OpeningQuestionSource(StrEnum):
    """Where a supervised session's opening question comes from.

    CHATBOT: the chatbot's own opening question, if it has one.
    SESSION: a question written for this session.
    NONE: no opening question; the student writes first.
    """

    CHATBOT = "chatbot"
    SESSION = "session"
    NONE = "none"


class SupervisedSessionStatus(StrEnum):
    ACTIVE = "active"
    ENDED = "ended"


class SessionRoomStatus(StrEnum):
    """Lifecycle of one room. CLOSED is terminal and triggers the summary."""

    OPEN = "open"
    PAUSED = "paused"
    CLOSED = "closed"


class RoomMessageRole(StrEnum):
    STUDENT = "student"
    ASSISTANT = "assistant"
    TEACHER = "teacher"


class FlagCategory(StrEnum):
    """What kind of content a room flag reports.

    Only personal data is detected today (pii-filter service). Behavioural
    categories are added here when a detector for them exists.
    """

    PERSONAL_DATA = "personal_data"


class PiiChoice(StrEnum):
    """What the user chose after being told their message contains personal data.

    ``mask``: every detection is replaced by a placeholder. ``keep``: only the
    always-masked types (IBAN, card, matricule) are, the rest reaches the LLM.
    """

    MASK = "mask"
    KEEP = "keep"


class FlagSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# ascending order, used to pick the most severe flag of a room
FLAG_SEVERITY_ORDER: tuple[FlagSeverity, ...] = (
    FlagSeverity.LOW,
    FlagSeverity.MEDIUM,
    FlagSeverity.HIGH,
)


class RoomSummaryStatus(StrEnum):
    """Progress of the end-of-room summary that replaces the transcript."""

    NONE = "none"
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class RoomSummaryErrorCode(StrEnum):
    """Why a room summary could not be generated. The transcript is deleted
    regardless, so the teacher sees this code in place of the summary."""

    LLM_UNAVAILABLE = "llm_unavailable"
    LLM_TIMEOUT = "llm_timeout"
    LLM_EMPTY = "llm_empty"
    ATTEMPTS_EXHAUSTED = "attempts_exhausted"


class RoomAccessErrorCode(StrEnum):
    """Machine-readable reason a student request on a room was refused.

    Returned as ``detail={"code": ...}`` so the student page can show a
    translated, non-technical message. Never 401: the frontend interceptor
    treats 401 as an expired teacher login and redirects to logout.
    """

    ROOM_NOT_FOUND = "room_not_found"
    SESSION_ENDED = "session_ended"
    ROOM_CLOSED = "room_closed"
    ROOM_PAUSED = "room_paused"
    ROOM_FULL = "room_full"
    SESSION_FULL = "session_full"
    PSEUDONYM_REQUIRED = "pseudonym_required"
    ROOM_ACCESS_REVOKED = "room_access_revoked"
    PII_FILTER_UNAVAILABLE = "pii_filter_unavailable"
    TRANSCRIPT_DELETED = "transcript_deleted"
    CHATBOT_UNAVAILABLE = "chatbot_unavailable"


class SupervisedEventKind(StrEnum):
    """SSE event names shared by the teacher and student event streams."""

    SNAPSHOT = "snapshot"
    SESSION = "session"
    ROOM = "room"
    MESSAGE = "message"
    FLAG = "flag"
    ACCESS_REVOKED = "access_revoked"
    HEARTBEAT = "heartbeat"


class ChatEndpoint(StrEnum):
    """Which chat route a completion was requested through."""

    CHAT = "chat"
    OPENAI_COMPAT = "openai_compat"
    ROOM = "room"


class ChatErrorKind(StrEnum):
    """Coarse class of a failed chat completion, for grouping in the admin panel."""

    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    UPSTREAM_ERROR = "upstream_error"
    INTERNAL = "internal"


class IndexState(StrEnum):
    """How a KB's vector collection compares with the desired index config.

    ``stale``: dense model, dim, distance or schema changed, queries return
    wrong results. ``outdated``: still correct, but a forced reindex would
    build it differently (sparse model, BM25 parameters, chunker).
    ``unknown``: no manifest recorded.
    """

    CURRENT = "current"
    OUTDATED = "outdated"
    STALE = "stale"
    UNKNOWN = "unknown"


class IndexMigrationOutcome(StrEnum):
    """Result of an admin request to migrate one KB to the desired config."""

    STARTED = "started"
    NOT_FOUND = "not_found"
    ALREADY_CURRENT = "already_current"
    JOB_ACTIVE = "job_active"
    OWNER_NOT_FOUND = "owner_not_found"
    FAILED = "failed"
