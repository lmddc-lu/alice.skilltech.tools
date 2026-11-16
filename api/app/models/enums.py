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
