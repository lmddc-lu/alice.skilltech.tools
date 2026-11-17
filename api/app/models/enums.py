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
    PRIVATE = "private"  # requires SSO login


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
    # H5P/SCORM preprocessing failed or produced no output
    PROCESSOR_FAILED = "processor_failed"
    # rag-pipeline reported failure or the call raised
    INGESTION_FAILED = "ingestion_failed"
    # rag-pipeline went stale or exceeded the absolute time budget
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
