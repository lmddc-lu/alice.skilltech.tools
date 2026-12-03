import json
import logging
import sys
import tempfile
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

from minio.error import S3Error
from urllib3.exceptions import HTTPError as Urllib3HTTPError

from api.haystack import HaystackClient
from config import Config
from core.chatbot_archive_format import ExportError
from core.chatbot_export import (
    PROGRESS_INTERVAL_SECONDS,
    ArchiveSummary,
    ExportCourseError,
    ExportMessage,
    build_archive,
    empty_directory,
)
from core.file_adapter import FileSourceAdapter
from core.file_formats import PROCESSOR_ONLY_EXTENSIONS, has_supported_extension
from core.moodle_adapter import MoodleSourceAdapter, failed_course_results
from core.moodle_export_client import (
    MoodleAccessException,
    MoodleAuthenticationError,
    MoodleConnectionError,
)
from core.nextcloud_adapter import NextCloudSourceAdapter
from core.processors import default_registry as processor_registry
from core.source_adapter import (
    CourseResult,
    PrunedFile,
    SourceAdapter,
    attach_course_results,
    attached_course_results,
)
from core.source_types import SourceType
from core.url_adapter import UrlSourceAdapter
from core.url_validation import log_effective_allowlists
from messaging.progress import ProgressPublisher
from messaging.rabbitmq import (
    QueueConfig,
    QueueNames,
    RabbitMQClient,
    RabbitMQNotConnectedError,
)
from metrics import (
    CHUNKS_CREATED,
    FILE_STAGE_DOWNLOAD,
    FILE_STAGE_INGEST,
    JOB_STATUS_AUTH_ERROR,
    JOB_STATUS_CANCELLED,
    JOB_STATUS_FAILED,
    JOB_TYPE_CONTENT_SYNC,
    JOB_TYPE_EXPORT,
    JOB_TYPE_INGESTION,
    JOB_TYPE_METADATA_SYNC,
    track_file_stage,
    track_job,
)
from storage.minio_client import MinioStorage, StorageListingError

logger = logging.getLogger(__name__)

# sync_error_code values sent on job failures, stored by the API as the
# knowledge base's last_sync_error. Mirrored by SyncErrorCode in
# api/app/models/enums.py.
SYNC_ERROR_MOODLE_DOWNLOAD_DENIED = "moodle_download_denied"

# generic user-facing message; specific converter error goes in error_detail for admin triage
USER_FACING_INGEST_ERROR = "Could not process file"

# archives are uploaded in parts of this size, one at a time
EXPORT_UPLOAD_PART_BYTES = 64 * 1024 * 1024

# failures of object storage or local disk during an export
_EXPORT_STORAGE_ERRORS = (StorageListingError, S3Error, Urllib3HTTPError, OSError)


def _export_failure(error: Exception) -> tuple[ExportError, str | None]:
    """(error_code, course_name) of a failed export."""
    if isinstance(error, ExportCourseError):
        return error.code, error.course_name
    if isinstance(error, _EXPORT_STORAGE_ERRORS):
        return ExportError.STORAGE_ERROR, None
    return ExportError.UNEXPECTED, None


class JobFileState:
    """Per-file lifecycle states published over job_progress_updates.

    Mirrors app.models.JobFileState. Pinned by test_jobfilestate_contract.py.
    """

    PENDING = "pending"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    INGESTING = "ingesting"
    INGESTED = "ingested"
    SKIPPED = "skipped"
    FAILED = "failed"


class JobFileErrorCode:
    """Stable failure codes for per-file FAILED states.

    Codes are stage-specific so a failed file tells you where in the
    pipeline it died without reading the traceback.

    Mirrors app.models.JobFileErrorCode. Pinned by test_jobfilestate_contract.py.
    """

    # ingestion succeeded but produced zero chunks (image-only PDF, scanned page)
    EMPTY_CONTENT = "empty_content"
    # could not fetch the file from object storage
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


class FailedFile(TypedDict):
    filename: str
    error: str


class SyncStats(TypedDict):
    """Result of _sync_with_hayhooks."""

    succeeded: int
    failed: int
    skipped: int
    failed_files: list[FailedFile]
    chunks_created: int


class IndexOperationError(Exception):
    """A Hayhooks document_management call reported failure."""


def _unwrap_hayhooks_result(response: dict | None, context: str) -> dict:
    """Unwrap the Hayhooks ``{"result": ...}`` envelope; raise unless it reports success."""
    payload = (response or {}).get("result", response) or {}
    if not payload.get("success", False):
        raise IndexOperationError(f"{context}: {payload.get('error', 'unknown error')}")
    return payload


def _inventory_key(file_id, filename: str | None) -> str | None:
    """Stable identity of a file in the vector index.

    Prefers the rename-proof file_id; falls back to the filename for files
    ingested without one (e.g. unenriched Moodle objects).
    """
    if file_id:
        return str(file_id)
    return filename or None


def _should_clear_index(objects_to_sync: list[dict], datasources: list[dict]) -> bool:
    """True when a sync with no collected files should empty the index.

    Only when nothing is selected either: the user deselected everything, so
    indexed leftovers must go or they keep surfacing as citations. An empty
    collection WITH selections present is more likely a storage-listing
    failure, and wiping the index on a blip would break the chatbot until the
    next full re-ingest - leave it untouched.
    """
    if objects_to_sync:
        return False
    return not any(ds.get("selected_files") for ds in datasources)


def _datasource_source_type(datasource: dict) -> SourceType:
    """Parse a datasource's source_type, naming the datasource on failure.

    Raises ValueError and fails the job: skipping the datasource would leave
    its files out of the collected set, and the orphan sweep would then
    delete their chunks from the index.
    """
    try:
        return SourceType.parse(datasource.get("source_type"))
    except ValueError as e:
        raise ValueError(f"Datasource {datasource.get('datasource_id')}: {e}") from e


# a Moodle failure raised before any course was tried fails every course
_MOODLE_ERRORS = (
    MoodleAuthenticationError,
    MoodleConnectionError,
    MoodleAccessException,
)


def _moodle_selections(datasources: list[dict]) -> list[tuple[str, list[str]]]:
    """(datasource_id, selected_files) of each Moodle datasource. A content
    sync message has the same keys, so it is passed as a one-item list."""
    return [
        (str(ds.get("datasource_id")), ds.get("selected_files", []))
        for ds in datasources
        if ds.get("source_type") == SourceType.MOODLE
    ]


def _failure_course_results(
    error: Exception,
    known_results: list[CourseResult] | None,
    moodle_selections: list[tuple[str, list[str]]],
) -> list[CourseResult]:
    """course_results of a failed content sync or ingestion, from the first
    source that has them:

    - the results the adapter attached to the exception;
    - the results of a content step that finished before a later step failed;
    - a failed result per selected Moodle course, for a Moodle failure raised
      before any course was tried;
    - none, for any other failure before content was ensured.
    """
    attached = attached_course_results(error)
    if attached is not None:
        return attached
    if known_results is not None:
        return known_results
    if isinstance(error, _MOODLE_ERRORS):
        return [
            result
            for datasource_id, selected_files in moodle_selections
            for result in failed_course_results(datasource_id, selected_files, error)
        ]
    return []


def _partition_by_inventory(
    objects_to_sync: list[dict], inventory: dict[str, dict], force_ocr: bool
) -> tuple[list[dict], set[str], list[dict]]:
    """Split the desired files against what the index already holds.

    Returns (to_ingest, keys_to_replace, skipped):
    - skipped: indexed with a matching content_etag, OCR state, and display
      filename, nothing to do;
    - keys_to_replace: indexed but changed - different content, a flipped
      OCR setting (which changes parse output), a changed display filename
      (a rename upstream must refresh the name citations show), or
      unverifiable stamps on either side - so their stale chunks must be
      deleted before re-ingestion;
    - to_ingest: everything not skipped, including brand-new files.
    """
    to_ingest: list[dict] = []
    skipped: list[dict] = []
    keys_to_replace: set[str] = set()

    for file_info in objects_to_sync:
        key = _inventory_key(file_info.get("file_id"), file_info.get("filename"))
        indexed = inventory.get(key) if key else None
        if key is None or indexed is None:
            to_ingest.append(file_info)
            continue

        current_etag = file_info.get("content_etag")
        indexed_etag = indexed.get("content_etag")
        indexed_ocr = indexed.get("force_ocr")
        unchanged = (
            current_etag is not None
            and indexed_etag is not None
            and current_etag == indexed_etag
            and indexed_ocr is not None
            and bool(indexed_ocr) == force_ocr
            and indexed.get("filename") == file_info.get("filename")
        )
        if unchanged:
            skipped.append(file_info)
        else:
            keys_to_replace.add(key)
            to_ingest.append(file_info)

    return to_ingest, keys_to_replace, skipped


class JobCancelledException(Exception):
    """Raised when a job is cancelled via RabbitMQ signal."""

    def __init__(self, job_id: str | None):
        self.job_id = job_id
        super().__init__(f"Job {job_id} was cancelled")


def _url_fetch_ids(message: dict) -> dict:
    """Entries of a URL pool fetch, so the API can mark them failed instead
    of leaving them fetching. Empty for any other metadata sync."""
    if "urls" not in message:
        return {}
    return {"url_ids": [entry["url_id"] for entry in message["urls"]]}


class SyncWorker:
    def __init__(self, config: Config):
        self.config = config
        self.mq_client: RabbitMQClient | None = None
        self.storage = MinioStorage(
            config.minio_url, config.minio_access_key, config.minio_secret_key
        )
        self.content_sync_queue = QueueConfig(QueueNames.CONTENT_SYNC)
        self.ingestion_queue = QueueConfig(QueueNames.INGESTION)
        self.metadata_sync_queue = QueueConfig(QueueNames.METADATA_SYNC)
        self.export_queue = QueueConfig(QueueNames.EXPORT)
        # publisher resolves mq_client lazily; start() wires it via _connect_rabbitmq
        self.progress = ProgressPublisher(lambda: self.mq_client)
        self.moodle = MoodleSourceAdapter(self.config, self.storage)
        self.adapters: dict[SourceType, SourceAdapter] = {
            SourceType.MOODLE: self.moodle,
            SourceType.NEXTCLOUD: NextCloudSourceAdapter(self.config, self.storage),
            SourceType.FILE: FileSourceAdapter(self.config, self.storage),
            SourceType.URL: UrlSourceAdapter(self.config, self.storage),
        }
        log_effective_allowlists()

    def _require_mq_client(self) -> RabbitMQClient:
        """The RabbitMQ client; raises before _connect_rabbitmq has set it."""
        if self.mq_client is None:
            raise RabbitMQNotConnectedError("RabbitMQ client is not connected")
        return self.mq_client

    def _progress_publisher(self) -> ProgressPublisher:
        # tests construct via __new__ and only set mq_client, so build on first access
        pub = self.__dict__.get("progress")
        if pub is None:
            pub = ProgressPublisher(lambda: self.mq_client)
            self.__dict__["progress"] = pub
        return pub

    def _get_adapter(self, source_type: SourceType) -> SourceAdapter:
        # lazy fallback for tests that construct via __new__
        registry = self.__dict__.get("adapters")
        if registry is None:
            config = getattr(self, "config", None)
            storage = getattr(self, "storage", None)
            moodle = self.__dict__.get("moodle") or MoodleSourceAdapter(config, storage)
            self.__dict__["moodle"] = moodle
            registry = {
                SourceType.MOODLE: moodle,
                SourceType.NEXTCLOUD: NextCloudSourceAdapter(config, storage),
                SourceType.FILE: FileSourceAdapter(config, storage),
                SourceType.URL: UrlSourceAdapter(config, storage),
            }
            self.__dict__["adapters"] = registry
        return registry[source_type]

    def _connect_rabbitmq(self):
        try:
            if self.mq_client:
                try:
                    self.mq_client.connection.close()
                except Exception:
                    pass
            self.mq_client = RabbitMQClient(self.config.rabbitmq_url)
            self.mq_client.setup_queue(self.content_sync_queue)
            self.mq_client.setup_queue(self.ingestion_queue)
            self.mq_client.setup_queue(self.metadata_sync_queue)
            self.mq_client.setup_queue(self.export_queue)
            logger.info("Successfully connected to RabbitMQ")
        except Exception as e:
            logger.error(f"Failed to connect to RabbitMQ: {e}")
            raise

    def _publish_progress(
        self,
        job_id,
        *,
        message: str | None = None,
        total_files: int | None = None,
        file: dict | None = None,
    ) -> None:
        self._progress_publisher().publish_progress(
            job_id, message=message, total_files=total_files, file=file
        )

    def _publish_file_state(
        self,
        job_id,
        *,
        file_id,
        filename: str,
        state: str,
        error_message: str | None = None,
        error_detail: str | None = None,
        error_code: str | None = None,
    ) -> None:
        self._progress_publisher().publish_file_state(
            job_id,
            file_id=file_id,
            filename=filename,
            state=state,
            error_message=error_message,
            error_detail=error_detail,
            error_code=error_code,
        )

    def process_metadata_sync_message(self, ch, method, properties, body):
        message = None
        job_id = None

        with track_job(JOB_TYPE_METADATA_SYNC) as job_status:
            try:
                message = json.loads(body)
                job_id = message.get("job_id")

                logger.info(
                    f"Processing metadata sync message (job_id={job_id}): "
                    f"{message.get('datasource_id')}"
                )

                datasource_id = message["datasource_id"]
                source_type = SourceType.parse(message.get("source_type"))
                owner_id = message.get("owner_id")
                force = message.get("force", False)

                if not owner_id:
                    raise ValueError("owner_id is required in metadata sync message")

                metadata = self._get_adapter(source_type).sync_metadata(message, force)

                # a URL pool's metadata sync is a fetch of its web pages;
                # the API reads one report per entry from url_entries
                result_key = (
                    "url_entries" if source_type == SourceType.URL else "courses"
                )
                completion_message = {
                    "job_id": job_id,
                    "datasource_id": datasource_id,
                    result_key: metadata,
                    "operation": "metadata_sync",
                }
                # the message was acked at claim (at-most-once, see
                # RabbitMQClient.start_consuming) and will never redeliver;
                # publishing an outcome is the only signal the API gets.
                self.mq_client.publish(
                    self.metadata_sync_queue.completed_name, completion_message
                )
                logger.info(
                    f"Completed metadata sync for datasource {datasource_id} (job_id={job_id})"
                )

            except (MoodleAuthenticationError, MoodleConnectionError) as e:
                job_status["value"] = JOB_STATUS_AUTH_ERROR
                logger.error(f"Authentication/Connection error in metadata sync: {e}")
                self._handle_auth_error(
                    method,
                    body,
                    str(e),
                    job_id,
                    error_detail=traceback.format_exc(),
                    error_kind="auth"
                    if isinstance(e, MoodleAuthenticationError)
                    else "connection",
                    course_results=[],
                )
            except Exception as e:
                job_status["value"] = JOB_STATUS_FAILED
                logger.error(f"Error processing metadata sync message: {e}")
                self._handle_error(
                    method,
                    body,
                    job_id,
                    error_msg=f"{type(e).__name__}: {e}",
                    error_detail=traceback.format_exc(),
                    course_results=[],
                )

    def process_content_sync_message(self, ch, method, properties, body):
        message = None
        job_id = None
        course_results: list[CourseResult] | None = None

        with track_job(JOB_TYPE_CONTENT_SYNC) as job_status:
            try:
                message = json.loads(body)
                job_id = message.get("job_id")

                logger.info(
                    f"Processing content sync message (job_id={job_id}): "
                    f"{message.get('datasource_id')}"
                )

                datasource_id = message["datasource_id"]
                source_type = SourceType.parse(message.get("source_type"))
                owner_id = message.get("owner_id")
                selected_files = message.get("selected_files", [])
                force = message.get("force", False)

                if not owner_id:
                    raise ValueError("owner_id is required in content sync message")

                files_downloaded, course_results = self._get_adapter(
                    source_type
                ).sync_content(message, selected_files, force)

                completion_message = {
                    "job_id": job_id,
                    "datasource_id": datasource_id,
                    "files_downloaded": files_downloaded,
                    "operation": "content_sync",
                    "course_results": course_results,
                }
                self.mq_client.publish(
                    self.content_sync_queue.completed_name, completion_message
                )
                logger.info(
                    f"Completed content sync for datasource {datasource_id} (job_id={job_id}). "
                    f"Downloaded {files_downloaded} files."
                )

            except MoodleAccessException as e:
                # valid token, but it lacks the file-download capability for
                # selected content: an authorization failure, so fail the job
                # in the auth bucket rather than letting it complete empty.
                job_status["value"] = JOB_STATUS_AUTH_ERROR
                logger.error(f"Access denied during content sync: {e}")
                self._handle_auth_error(
                    method,
                    body,
                    str(e),
                    job_id,
                    error_detail=traceback.format_exc(),
                    error_kind="auth",
                    course_results=_failure_course_results(
                        e, course_results, _moodle_selections([message or {}])
                    ),
                )
            except (MoodleAuthenticationError, MoodleConnectionError) as e:
                job_status["value"] = JOB_STATUS_AUTH_ERROR
                logger.error(f"Authentication/Connection error in content sync: {e}")
                self._handle_auth_error(
                    method,
                    body,
                    str(e),
                    job_id,
                    error_detail=traceback.format_exc(),
                    error_kind="auth"
                    if isinstance(e, MoodleAuthenticationError)
                    else "connection",
                    course_results=_failure_course_results(
                        e, course_results, _moodle_selections([message or {}])
                    ),
                )
            except Exception as e:
                job_status["value"] = JOB_STATUS_FAILED
                logger.error(f"Error processing content sync message: {e}")
                self._handle_error(
                    method,
                    body,
                    job_id,
                    error_msg=f"{type(e).__name__}: {e}",
                    error_detail=traceback.format_exc(),
                    course_results=_failure_course_results(
                        e, course_results, _moodle_selections([message or {}])
                    ),
                )

    def process_ingestion_message(self, ch, method, properties, body):
        """KB sync with automatic content download."""
        message = None
        job_id = None
        course_results: list[CourseResult] | None = None

        with track_job(JOB_TYPE_INGESTION) as job_status:
            try:
                message = json.loads(body)
                job_id = message.get("job_id")

                logger.info(
                    f"Processing KB sync message (job_id={job_id}): "
                    f"KB={message.get('knowledge_base_id')}"
                )

                kb_id = message["knowledge_base_id"]
                kb_name = message["knowledge_base_name"]
                kb_description = message["knowledge_base_description"]
                owner_id = message.get("owner_id")
                datasources = message["datasources"]
                haystack_url = message["haystack_url"]
                force = message.get("force", False)
                force_ocr = message.get("force_ocr", False)
                # forwarded to the rag-pipeline so it builds with the config the
                # API recorded; absent => pipeline falls back to its own env.
                embedding_config = message.get("embedding_config")

                if not owner_id:
                    raise ValueError("owner_id is required in ingestion message")

                self._publish_progress(job_id, message="Starting ingestion")

                haystack_client = HaystackClient(
                    haystack_url,
                    embedding_config=embedding_config,
                    STALE_TIMEOUT=self.config.haystack_stale_timeout,
                    ABSOLUTE_TIMEOUT=self.config.haystack_absolute_timeout,
                )
                try:
                    status = haystack_client.get_status()
                    logger.info(f"Connected to Hayhooks: {status}")
                except Exception as e:
                    raise Exception(f"Failed to connect to Hayhooks: {e}")
                self._publish_progress(
                    job_id, message="Connected to processing service"
                )

                (
                    total_downloaded,
                    pruned_files,
                    course_results,
                ) = self._ensure_content_available(datasources, owner_id, force)
                logger.info(f"Downloaded {total_downloaded} missing files")
                self._publish_progress(
                    job_id,
                    message=f"Downloaded {total_downloaded} files from storage",
                )

                # files pruned from storage because they no longer exist
                # upstream leave stale chunks in the index; delete those too so
                # they stop surfacing as citations. Prefer the stable file_id
                # (rename-proof); fall back to basename for chunks without one.
                # Best-effort: a failure here must not fail the sync.
                if pruned_files:
                    try:
                        file_ids = [
                            p["file_id"] for p in pruned_files if p.get("file_id")
                        ]
                        fallback_names = [
                            p["basename"] for p in pruned_files if not p.get("file_id")
                        ]
                        result = haystack_client.delete_documents(
                            file_ids=file_ids or None,
                            file_names=fallback_names or None,
                            index_name=kb_id,
                        )
                        payload = _unwrap_hayhooks_result(
                            result, f"Prune delete failed for index {kb_id}"
                        )
                        removed = payload.get("total_documents_removed", "?")
                        logger.info(
                            f"Pruned {len(pruned_files)} stale file(s) from index "
                            f"{kb_id}: {removed} document(s) removed"
                        )
                    except Exception as e:
                        logger.warning(
                            f"Failed to prune stale documents from index {kb_id}: {e}"
                        )

                objects_to_sync = self._collect_datasource_files(datasources, owner_id)
                n_files = len(objects_to_sync) if objects_to_sync else 0
                self._publish_progress(
                    job_id,
                    message=f"Collected {n_files} files for processing",
                    total_files=n_files,
                )

                # a sync with nothing selected must still empty the index, or
                # deselected files keep serving as citations forever (a forced
                # sync cannot clear them either: recreate_index rides on the
                # first ingest and there is none). Deletion is the sync's
                # entire effect here, so failures raise and fail the job.
                if _should_clear_index(objects_to_sync, datasources):
                    self._clear_index_leftovers(haystack_client, kb_id)
                elif not objects_to_sync:
                    logger.warning(
                        f"No files collected for KB {kb_id} despite selections; "
                        f"leaving the index untouched (possible storage "
                        f"listing failure)"
                    )

                sync_stats = self._sync_with_hayhooks(
                    haystack_client,
                    kb_id,
                    kb_name,
                    kb_description,
                    objects_to_sync,
                    force,
                    force_ocr=force_ocr,
                    job_id=job_id,
                )
                logger.info(f"Synced KB {kb_id} with Hayhooks: {sync_stats}")

                # zero succeeded and zero skipped means a broken KB; fail so the
                # user can retry. partial success (or unchanged files) still
                # completes.
                succeeded = sync_stats["succeeded"]
                failed = sync_stats["failed"]
                skipped = sync_stats["skipped"]
                if succeeded == 0 and skipped == 0 and failed > 0:
                    raise Exception(
                        f"All {failed} files failed to ingest into KB {kb_id}; "
                        f"see job files for per-file errors"
                    )

                completion_message = {
                    "job_id": job_id,
                    "knowledge_base_id": kb_id,
                    "files_processed": len(objects_to_sync),
                    "files_succeeded": succeeded,
                    "files_failed": failed,
                    "files_skipped": skipped,
                    "failed_files": sync_stats["failed_files"],
                    "files_downloaded": total_downloaded,
                    "chunks_created": sync_stats["chunks_created"],
                    "haystack_index_name": kb_name,
                    # a forced sync recreates the Qdrant collection; the API uses
                    # this to know it can re-stamp the KB's index manifest.
                    "force": force,
                    "course_results": course_results,
                }
                self.mq_client.publish(
                    self.ingestion_queue.completed_name, completion_message
                )

                CHUNKS_CREATED.inc(sync_stats["chunks_created"])
                logger.info(
                    f"Published completion message for KB {kb_id} (job_id={job_id}): "
                    f"{succeeded} succeeded, {failed} failed, {skipped} skipped"
                )

            except JobCancelledException:
                job_status["value"] = JOB_STATUS_CANCELLED
                logger.info(f"Job {job_id} cancelled, no completion published")
            except MoodleAccessException as e:
                # valid token, but it lacks the file-download capability for
                # selected content: an authorization failure, so fail the job
                # in the auth bucket rather than letting it complete empty.
                job_status["value"] = JOB_STATUS_AUTH_ERROR
                logger.error(f"Access denied during ingestion: {e}")
                self._handle_auth_error(
                    method,
                    body,
                    str(e),
                    job_id,
                    error_detail=traceback.format_exc(),
                    error_kind="auth",
                    sync_error_code=SYNC_ERROR_MOODLE_DOWNLOAD_DENIED,
                    course_results=_failure_course_results(
                        e,
                        course_results,
                        _moodle_selections((message or {}).get("datasources", [])),
                    ),
                )
            except (MoodleAuthenticationError, MoodleConnectionError) as e:
                job_status["value"] = JOB_STATUS_AUTH_ERROR
                logger.error(f"Authentication/Connection error in ingestion: {e}")
                self._handle_auth_error(
                    method,
                    body,
                    str(e),
                    job_id,
                    error_detail=traceback.format_exc(),
                    error_kind="auth"
                    if isinstance(e, MoodleAuthenticationError)
                    else "connection",
                    course_results=_failure_course_results(
                        e,
                        course_results,
                        _moodle_selections((message or {}).get("datasources", [])),
                    ),
                )
            except Exception as e:
                job_status["value"] = JOB_STATUS_FAILED
                logger.error(f"Error processing KB sync message: {e}")
                self._handle_error(
                    method,
                    body,
                    job_id,
                    error_msg=f"{type(e).__name__}: {e}",
                    error_detail=traceback.format_exc(),
                    course_results=_failure_course_results(
                        e,
                        course_results,
                        _moodle_selections((message or {}).get("datasources", [])),
                    ),
                )

    def process_export_message(self, ch, method, properties, body):
        """Build a chatbot archive, upload it and report the outcome.

        Progress is published from this thread only, because the pika
        connection is not thread-safe. A cancelled export publishes nothing.
        The local archive is deleted whatever the outcome.
        """
        job_id = None
        out_path: Path | None = None

        with track_job(JOB_TYPE_EXPORT) as job_status:
            try:
                message: ExportMessage = json.loads(body)
                job_id = message["job_id"]
                logger.info(f"Processing export job {job_id}")
                out_path = Path(self.config.export_tmp_dir) / f"{job_id}.zip"
                summary = self._build_and_upload_archive(message, out_path)
                self._require_mq_client().publish(
                    self.export_queue.completed_name,
                    {
                        "job_id": job_id,
                        "size_bytes": summary.size_bytes,
                        "entry_count": summary.entry_count,
                    },
                )
                logger.info(
                    f"Export job {job_id} completed: {summary.entry_count} entries, "
                    f"{summary.size_bytes} bytes"
                )
            except JobCancelledException:
                job_status["value"] = JOB_STATUS_CANCELLED
                logger.info(f"Export job {job_id} cancelled, nothing published")
            except Exception as e:
                job_status["value"] = JOB_STATUS_FAILED
                logger.error(f"Export job {job_id} failed: {e}", exc_info=True)
                self._publish_export_failure(job_id, e)
            finally:
                if out_path is not None:
                    out_path.unlink(missing_ok=True)

    def _build_and_upload_archive(
        self, message: ExportMessage, out_path: Path
    ) -> ArchiveSummary:
        job_id = message["job_id"]
        mq_client = self._require_mq_client()

        def check_cancelled() -> None:
            if mq_client.is_job_cancelled(job_id):
                raise JobCancelledException(job_id)

        summary = build_archive(
            message,
            storage=self.storage,
            bucket=self.config.bucket_name,
            moodle_adapter=self.moodle,
            out_path=out_path,
            exported_at=datetime.now(UTC),
            on_progress=lambda text: self._publish_progress(job_id, message=text),
            check_cancelled=check_cancelled,
            clock=time.monotonic,
        )

        check_cancelled()
        self._publish_progress(job_id, message="Uploading archive")
        last_sent = time.monotonic()

        def on_part(done: int, total: int) -> None:
            nonlocal last_sent
            check_cancelled()
            if time.monotonic() - last_sent >= PROGRESS_INTERVAL_SECONDS:
                self._publish_progress(job_id, message="Uploading archive")
                last_sent = time.monotonic()

        self.storage.upload_multipart(
            self.config.bucket_name,
            message["archive_key"],
            out_path,
            EXPORT_UPLOAD_PART_BYTES,
            on_part,
        )
        return summary

    def _publish_export_failure(self, job_id: str | None, error: Exception) -> None:
        code, course_name = _export_failure(error)
        try:
            self._require_mq_client().publish(
                self.export_queue.failed_name,
                {
                    "job_id": job_id,
                    "error_code": code.value,
                    "error": f"{type(error).__name__}: {error}",
                    "course_name": course_name,
                },
            )
        except Exception as e:
            logger.error(f"Error publishing export failure for job {job_id}: {e}")

    def _sync_with_hayhooks(
        self,
        client: HaystackClient,
        kb_id: str,
        kb_name: str,
        kb_description: str,
        objects_to_sync: list[dict],
        force: bool = False,
        force_ocr: bool = False,
        job_id: str | None = None,
    ) -> SyncStats:
        """Orchestrate file sync with the Hayhooks ingestion pipeline.

        A forced sync recreates the collection and ingests everything. An
        incremental sync compares the index inventory against storage etags:
        unchanged files are skipped, changed ones replace their stale chunks,
        and indexed files no longer selected are deleted.

        Per-file failures skip-and-continue; the caller decides partial
        success from the returned counts. JobCancelledException bubbles
        up to the handler.
        """
        logger.info(f"Starting sync with Hayhooks for KB: {kb_name} (ID: {kb_id})")
        logger.info(f"Files to process: {len(objects_to_sync)}")

        stats: SyncStats = {
            "succeeded": 0,
            "failed": 0,
            "skipped": 0,
            "failed_files": [],
            "chunks_created": 0,
        }

        if not objects_to_sync:
            logger.info("No files to sync")
            return stats

        files_to_process = objects_to_sync
        keys_to_replace: set[str] = set()
        if not force:
            files_to_process, keys_to_replace = self._skip_unchanged_files(
                client, kb_id, objects_to_sync, force_ocr, job_id, stats
            )
            if not files_to_process:
                logger.info(
                    f"All {stats['skipped']} file(s) unchanged for KB {kb_id}, "
                    f"nothing to ingest"
                )
                return stats

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_dir_path = Path(temp_dir)
            files_to_ingest = self._prepare_files_for_ingestion(
                files_to_process, temp_dir_path, job_id, stats
            )

            if not files_to_ingest:
                logger.warning("No valid files to ingest after processing")
                return stats

            self._ingest_prepared_files(
                client,
                files_to_ingest,
                kb_id,
                force,
                force_ocr,
                job_id,
                stats,
                keys_to_replace,
            )

        logger.info(
            f"Completed sync with Hayhooks for KB {kb_name} (ID: {kb_id}): "
            f"{stats['succeeded']} succeeded, {stats['failed']} failed, "
            f"{stats['skipped']} skipped"
        )
        return stats

    def _skip_unchanged_files(
        self,
        client: HaystackClient,
        kb_id: str,
        objects_to_sync: list[dict],
        force_ocr: bool,
        job_id: str | None,
        stats: SyncStats,
    ) -> tuple[list[dict], set[str]]:
        """Resolve the incremental-sync skip set against the index inventory.

        Publishes SKIPPED for files already indexed with matching content
        and OCR state, deletes indexed files that are no longer selected,
        and returns (files_to_ingest, keys_to_replace) where keys_to_replace
        identifies files whose stale chunks must be deleted before
        re-ingestion.
        """
        inventory = self._fetch_index_inventory(client, kb_id)
        to_ingest, keys_to_replace, skipped = _partition_by_inventory(
            objects_to_sync, inventory, force_ocr
        )

        for file_info in skipped:
            stats["skipped"] += 1
            self._publish_file_state(
                job_id,
                file_id=file_info.get("file_id"),
                filename=file_info["filename"],
                state=JobFileState.SKIPPED,
                error_message="Unchanged since last sync",
            )

        self._delete_index_orphans(client, kb_id, inventory, objects_to_sync)

        logger.info(
            f"Incremental sync for KB {kb_id}: {len(skipped)} unchanged file(s) "
            f"skipped, {len(to_ingest)} to ingest "
            f"({len(keys_to_replace)} replacing stale chunks)"
        )
        return to_ingest, keys_to_replace

    def _fetch_index_inventory(
        self, client: HaystackClient, kb_id: str
    ) -> dict[str, dict]:
        """Inventory key → entry for every file currently in the index.

        Raises on failure: without the inventory an incremental sync cannot
        tell changed files from unchanged ones, and re-ingesting a changed
        file without deleting its old chunks would leave stale citations.
        """
        response = client.get_index_inventory(kb_id)
        payload = _unwrap_hayhooks_result(
            response, f"Index inventory failed for {kb_id}"
        )

        inventory: dict[str, dict] = {}
        for entry in payload.get("files", []):
            key = _inventory_key(entry.get("file_id"), entry.get("filename"))
            if key:
                inventory[key] = entry
        return inventory

    def _delete_index_orphans(
        self,
        client: HaystackClient,
        kb_id: str,
        inventory: dict[str, dict],
        objects_to_sync: list[dict],
    ) -> None:
        """Delete indexed files that are no longer part of the KB selection.

        A forced sync clears these by recreating the collection; an
        incremental sync must delete them explicitly or deselected/deleted
        files keep surfacing as citations. Raises on failure: completing the
        job while deleted content keeps serving would hide the failure from
        the user, and the next sync retries the same orphans.
        """
        desired_keys = {
            _inventory_key(f.get("file_id"), f.get("filename")) for f in objects_to_sync
        }
        orphans = [entry for key, entry in inventory.items() if key not in desired_keys]
        if not orphans:
            return

        self._delete_indexed_entries(client, kb_id, orphans)

    def _delete_indexed_entries(
        self, client: HaystackClient, kb_id: str, entries: list[dict]
    ) -> None:
        """Delete the given inventory entries from the index. Raises on failure.

        Matches by stable file_id where the entry carries one, by filename
        otherwise (legacy chunks ingested without an id).
        """
        file_ids = [e["file_id"] for e in entries if e.get("file_id")]
        file_names = [
            e["filename"] for e in entries if not e.get("file_id") and e.get("filename")
        ]
        result = client.delete_documents(
            file_ids=file_ids or None,
            file_names=file_names or None,
            index_name=kb_id,
        )
        payload = _unwrap_hayhooks_result(result, f"Index delete failed for {kb_id}")
        removed = payload.get("total_documents_removed", "?")
        logger.info(
            f"Removed {len(entries)} no-longer-selected file(s) from index "
            f"{kb_id}: {removed} document(s) removed"
        )

    def _clear_index_leftovers(self, client: HaystackClient, kb_id: str) -> None:
        """Empty the index of a KB whose selection is now empty.

        Raises on failure: unlike incremental orphan cleanup (a side task of
        a sync that still ingests), here the deletion is the sync's entire
        effect, and completing the job while stale content keeps serving
        would hide the failure from the user.
        """
        inventory = self._fetch_index_inventory(client, kb_id)
        if not inventory:
            logger.info(f"Index {kb_id} already empty, nothing to clear")
            return
        self._delete_indexed_entries(client, kb_id, list(inventory.values()))

    def _record_file_failure(
        self,
        stats: SyncStats,
        job_id: str | None,
        file_id,
        filename: str,
        *,
        error_detail: str,
        short_error: str,
        error_code: str | None = None,
    ) -> None:
        # paired so state-publish and counter-bump can't drift
        self._publish_file_state(
            job_id,
            file_id=file_id,
            filename=filename,
            state=JobFileState.FAILED,
            error_message=USER_FACING_INGEST_ERROR,
            error_detail=error_detail,
            error_code=error_code,
        )
        stats["failed"] += 1
        stats["failed_files"].append({"filename": filename, "error": short_error})

    def _record_unsupported_format(
        self,
        stats: SyncStats,
        job_id: str | None,
        file_id,
        filename: str,
        *,
        reason: str,
    ) -> None:
        logger.info(f"Not ingesting {filename}: {reason}")
        self._record_file_failure(
            stats,
            job_id,
            file_id,
            filename,
            error_detail=reason,
            short_error=f"Unsupported format: {reason}",
            error_code=JobFileErrorCode.UNSUPPORTED_FORMAT,
        )

    def _prepare_files_for_ingestion(
        self,
        objects_to_sync: list[dict],
        temp_dir: Path,
        job_id: str | None,
        stats: SyncStats,
    ) -> list[dict]:
        """Download + optionally process each source file. Skip-and-continue on failure."""
        files_to_ingest: list[dict] = []
        for file_info in objects_to_sync:
            prepared = self._prepare_single_file(file_info, temp_dir, job_id, stats)
            if prepared is not None:
                files_to_ingest.append(prepared)
        return files_to_ingest

    def _prepare_single_file(
        self,
        file_info: dict,
        temp_dir: Path,
        job_id: str | None,
        stats: SyncStats,
    ) -> dict | None:
        """Download + process one file. Returns None if recorded as failure in stats."""
        storage_file_path = file_info["path"]
        original_filename = file_info.get("filename", storage_file_path.name)
        file_id = file_info.get("file_id")
        mime_type = file_info.get("mime_type")
        source_url = file_info.get("source_url")
        content_etag = file_info.get("content_etag")

        # Moodle attaches files of any type; one the pipeline cannot read
        # would only fail in docling, on every sync
        if not has_supported_extension(storage_file_path):
            self._record_unsupported_format(
                stats,
                job_id,
                file_id,
                original_filename,
                reason=f"Unsupported file extension {storage_file_path.suffix!r}",
            )
            return None

        self._publish_file_state(
            job_id,
            file_id=file_id,
            filename=original_filename,
            state=JobFileState.DOWNLOADING,
        )
        local_path = temp_dir / storage_file_path.name
        try:
            with track_file_stage(FILE_STAGE_DOWNLOAD):
                self.storage.download_file(
                    self.config.bucket_name, str(storage_file_path), local_path
                )
            logger.debug(f"Downloaded {storage_file_path.name} from storage")
        except Exception as e:
            logger.error(f"Error downloading file {storage_file_path}: {e}")
            self._record_file_failure(
                stats,
                job_id,
                file_id,
                original_filename,
                error_detail=f"Download error: {e}\n{traceback.format_exc()}",
                short_error=f"Download error: {e}",
                error_code=JobFileErrorCode.DOWNLOAD_FAILED,
            )
            return None

        if (
            local_path.suffix.lower() in PROCESSOR_ONLY_EXTENSIONS
            and processor_registry.find(local_path) is None
        ):
            self._record_unsupported_format(
                stats,
                job_id,
                file_id,
                original_filename,
                reason=(
                    f"{local_path.suffix} file is not a SCORM, cmi5 or H5P "
                    f"package: none of imsmanifest.xml, cmi5.xml or h5p.json "
                    f"is at its root"
                ),
            )
            return None

        try:
            processed_file = self._process_uploaded_file(local_path, temp_dir)
            if not (processed_file and processed_file.exists()):
                logger.warning(f"Failed to process file: {storage_file_path.name}")
                self._record_file_failure(
                    stats,
                    job_id,
                    file_id,
                    original_filename,
                    error_detail="File preprocessing produced no output",
                    short_error="File preprocessing produced no output",
                    error_code=JobFileErrorCode.PROCESSOR_FAILED,
                )
                return None

            ingest_entry = {
                "path": processed_file,
                "file_id": file_id,
                "filename": original_filename,
                "mime_type": mime_type,
            }
            if source_url:
                ingest_entry["source_url"] = source_url
            if content_etag:
                # stamped into every chunk so the next incremental sync can
                # skip the file when the storage etag still matches
                ingest_entry["content_etag"] = content_etag
            self._publish_file_state(
                job_id,
                file_id=file_id,
                filename=original_filename,
                state=JobFileState.DOWNLOADED,
            )
            return ingest_entry
        except Exception as e:
            logger.error(f"Error preparing file {storage_file_path}: {e}")
            self._record_file_failure(
                stats,
                job_id,
                file_id,
                original_filename,
                error_detail=f"Preparation error: {e}\n{traceback.format_exc()}",
                short_error=f"Preparation error: {e}",
                error_code=JobFileErrorCode.PROCESSOR_FAILED,
            )
            return None

    def _ingest_prepared_files(
        self,
        client: HaystackClient,
        files_to_ingest: list[dict],
        kb_id: str,
        force: bool,
        force_ocr: bool,
        job_id: str | None,
        stats: SyncStats,
        keys_to_replace: set[str],
    ) -> None:
        """Submit each prepared file to Haystack in turn.

        recreate_index is honored only on the first successful ingest: an
        initial failure must not silently drop the recreate and leave the
        old index in place. keys_to_replace identifies files whose stale
        chunks must be deleted right before their re-ingestion; each key is
        consumed after its delete so files sharing a key delete only once.
        """
        pending_recreate = force
        total = len(files_to_ingest)
        for idx, file_info in enumerate(files_to_ingest):
            succeeded = self._ingest_one_file(
                client,
                file_info,
                kb_id,
                pending_recreate,
                force_ocr,
                job_id,
                stats,
                keys_to_replace,
                position=(idx + 1, total),
            )
            if succeeded:
                pending_recreate = False

    def _replace_stale_chunks(
        self, client: HaystackClient, kb_id: str, file_id, filename: str
    ) -> None:
        """Delete a changed file's indexed chunks so re-ingestion replaces them.

        Runs right before that file's ingestion (not upfront) so an earlier
        preparation failure leaves the old version serving. Raises on
        failure: ingesting without the delete would leave stale chunks
        alongside the new ones.
        """
        result = client.delete_documents(
            file_ids=[str(file_id)] if file_id else None,
            file_names=[filename] if not file_id else None,
            index_name=kb_id,
        )
        payload = _unwrap_hayhooks_result(
            result, f"Stale-chunk delete failed for {filename} in index {kb_id}"
        )
        removed = payload.get("total_documents_removed", "?")
        logger.info(
            f"Replaced stale chunks for changed file {filename} in index "
            f"{kb_id}: {removed} document(s) removed"
        )

    def _ingest_one_file(
        self,
        client: HaystackClient,
        file_info: dict,
        kb_id: str,
        recreate_index: bool,
        force_ocr: bool,
        job_id: str | None,
        stats: SyncStats,
        keys_to_replace: set[str],
        *,
        position: tuple[int, int],
    ) -> bool:
        """Ingest one prepared file. Returns True iff it ended up INGESTED."""
        file_id = file_info.get("file_id")
        filename = file_info["filename"]
        idx, total = position

        if self._require_mq_client().is_job_cancelled(job_id):
            logger.info(f"Job {job_id} cancelled, stopping ingestion")
            self._publish_progress(job_id, message="Job cancelled")
            raise JobCancelledException(job_id)

        self._publish_file_state(
            job_id,
            file_id=file_id,
            filename=filename,
            state=JobFileState.INGESTING,
        )
        logger.info(f"Ingesting file {idx}/{total}: {filename}")

        key = _inventory_key(file_id, filename)
        if key in keys_to_replace:
            try:
                self._replace_stale_chunks(client, kb_id, file_id, filename)
            except Exception as e:
                logger.exception(f"Stale-chunk delete failed for {filename}")
                self._record_file_failure(
                    stats,
                    job_id,
                    file_id,
                    filename,
                    error_detail=(
                        f"Failed to delete stale chunks before re-ingestion: {e}\n"
                        f"{traceback.format_exc()}"
                    ),
                    short_error=f"Stale-chunk delete failed: {e}",
                    error_code=JobFileErrorCode.INGESTION_FAILED,
                )
                return False
            # consume the key: when two selected files share it (same
            # filename, no file_id) the second one's delete would wipe the
            # chunks the first one just ingested
            keys_to_replace.discard(key)

        # keep progress_updated_at ticking during slow docling runs so mark_stalled_jobs doesn't reap us
        on_haystack_progress = self._progress_publisher().haystack_tick_handler(
            job_id,
            filename,
            pct_step=self.config.haystack_progress_pct_step,
            max_interval_seconds=self.config.haystack_progress_max_interval_seconds,
        )

        try:
            with track_file_stage(FILE_STAGE_INGEST):
                result = client.ingest_files(
                    file_infos=[file_info],
                    index_name=kb_id,
                    recreate_index=recreate_index,
                    force_ocr=force_ocr,
                    on_progress=on_haystack_progress,
                    cancel_check=lambda: self._require_mq_client().is_job_cancelled(
                        job_id
                    ),
                    client_job_id=job_id,
                )
        except Exception as e:
            logger.exception(f"Ingestion raised for {filename}")
            self._record_file_failure(
                stats,
                job_id,
                file_id,
                filename,
                error_detail=f"Ingestion raised: {e}\n{traceback.format_exc()}",
                short_error=f"Ingestion raised: {e}",
                error_code=JobFileErrorCode.INGESTION_FAILED,
            )
            return False

        if result.cancelled:
            # in-flight file marked SKIPPED (no INGESTED|FAILED resolution), then bubble up
            self._publish_file_state(
                job_id,
                file_id=file_id,
                filename=filename,
                state=JobFileState.SKIPPED,
                error_message="Job cancelled",
            )
            self._publish_progress(job_id, message="Job cancelled")
            raise JobCancelledException(job_id)

        if not result.success:
            raw_err = result.error or "Ingestion failed"
            logger.warning(
                f"Ingestion failed for {filename}: {raw_err} "
                f"(detail: {result.error_detail})"
            )
            error_detail = result.error_detail or raw_err
            if result.haystack_job_id:
                # join key into the rag-pipeline's logs and Redis job store
                error_detail += f"\nhaystack_job_id={result.haystack_job_id}"
            self._record_file_failure(
                stats,
                job_id,
                file_id,
                filename,
                error_detail=error_detail,
                short_error=raw_err,
                error_code=JobFileErrorCode.INGESTION_TIMEOUT
                if result.timed_out
                else JobFileErrorCode.INGESTION_FAILED,
            )
            return False

        # docling can report success with zero chunks (image-only PDF, scanned page); surface as failure
        if not result.documents_ingested:
            empty_err = "File parsed but no text content extracted"
            logger.warning(f"Empty ingestion result for {filename}: {empty_err}")
            self._record_file_failure(
                stats,
                job_id,
                file_id,
                filename,
                error_detail=empty_err,
                short_error=empty_err,
                error_code=JobFileErrorCode.EMPTY_CONTENT,
            )
            return False

        stats["succeeded"] += 1
        stats["chunks_created"] += result.documents_ingested
        logger.info(
            f"File {idx}/{total} complete: {result.documents_ingested} documents"
        )
        self._publish_file_state(
            job_id,
            file_id=file_id,
            filename=filename,
            state=JobFileState.INGESTED,
        )
        return True

    def _ensure_content_available(
        self, datasources: list[dict], owner_id: str, force: bool = False
    ) -> tuple[int, list[PrunedFile], list[CourseResult]]:
        """Ensure selected content is in storage; dispatches per SourceAdapter.

        Returns (files_downloaded, pruned, course_results). pruned is a list
        of {"file_id", "basename"} records for storage objects removed
        because they no longer exist upstream; the caller deletes the
        matching documents from the vector index.

        Every datasource is tried. The courses of a Moodle datasource whose
        client failed get a failed result. When any datasource failed, the
        first failure is re-raised after the last datasource, with every
        course result attached.
        """
        typed = [(ds, _datasource_source_type(ds)) for ds in datasources]
        total_downloaded = 0
        pruned_records: list[PrunedFile] = []
        course_results: list[CourseResult] = []
        first_error: Exception | None = None

        for datasource, source_type in typed:
            selected_files = datasource.get("selected_files", [])
            datasource_id = datasource.get("datasource_id")
            ds_owner_id = datasource.get("owner_id", owner_id)

            if not selected_files:
                logger.info(f"No selected files for datasource {datasource_id}")
                continue

            logger.info(f"Ensuring content availability for datasource {datasource_id}")
            try:
                downloaded, pruned, results = self._get_adapter(
                    source_type
                ).ensure_content(datasource, ds_owner_id, selected_files, force)
            except Exception as e:
                logger.error(
                    f"Ensuring content for datasource {datasource_id} failed: {e}"
                )
                attached = attached_course_results(e)
                if attached is not None:
                    course_results.extend(attached)
                elif source_type == SourceType.MOODLE:
                    course_results.extend(
                        failed_course_results(str(datasource_id), selected_files, e)
                    )
                first_error = first_error or e
                continue
            total_downloaded += downloaded
            pruned_records.extend(pruned)
            course_results.extend(results)

        if first_error is not None:
            attach_course_results(first_error, course_results)
            raise first_error
        return total_downloaded, pruned_records, course_results

    def _collect_datasource_files(
        self, datasources: list[dict], owner_id: str
    ) -> list[dict]:
        """Collect files by dispatching to source adapters.

        Adapters return dicts with at least path/filename/mime_type;
        Moodle also adds source_url/file_id.
        """
        objects_to_sync: list[dict] = []

        for datasource in datasources:
            source_type = _datasource_source_type(datasource)

            if not datasource.get("selected_files"):
                logger.warning(
                    f"No selected files for datasource "
                    f"{datasource.get('datasource_id')}"
                )
                continue

            logger.info(
                f"Processing datasource {datasource.get('datasource_id')} "
                f"(type: {source_type.name})"
            )
            objects_to_sync.extend(
                self._get_adapter(source_type).collect_files(datasource, owner_id)
            )

        logger.info(f"Total files collected for sync: {len(objects_to_sync)}")
        return objects_to_sync

    def _process_uploaded_file(self, file_path: Path, temp_dir: Path) -> Path | None:
        """Convert via the processor registry, or pass through. None on failure."""
        processor = processor_registry.find(file_path)
        if processor is None:
            return file_path
        try:
            return processor.process(file_path, temp_dir)
        except Exception:
            logger.error(
                "Processor %s failed for %s",
                processor.name,
                file_path.name,
                exc_info=True,
            )
            return None

    def _build_failure_payload(
        self,
        routing_key: str,
        message: dict,
        job_id: str | None,
        error_msg: str,
        error_detail: str | None,
        error_kind: str | None = None,
        sync_error_code: str | None = None,
        *,
        course_results: list[CourseResult],
    ) -> tuple[str, dict] | None:
        """Build (queue, payload) for a job-level failure. Keeps both error handlers in lockstep.

        error_kind is the failure-dashboard bucket, set here where the
        exception type is known; without it the API falls back to
        string-matching on the error message. sync_error_code is the reason
        shown to the chatbot owner; without it the API stores "failed".
        course_results go on the content sync and ingestion payloads only.
        """
        base: dict = {"job_id": job_id, "error": error_msg}
        if error_detail:
            base["error_detail"] = error_detail
        if error_kind:
            base["error_kind"] = error_kind
        if sync_error_code:
            base["sync_error_code"] = sync_error_code
        if routing_key == QueueNames.METADATA_SYNC:
            return (
                self.metadata_sync_queue.failed_name,
                {
                    **base,
                    "datasource_id": message.get("datasource_id"),
                    "operation": "metadata_sync",
                    **_url_fetch_ids(message),
                },
            )
        if routing_key == QueueNames.CONTENT_SYNC:
            return (
                self.content_sync_queue.failed_name,
                {
                    **base,
                    "datasource_id": message.get("datasource_id"),
                    "operation": "content_sync",
                    "files_downloaded": 0,
                    "course_results": course_results,
                },
            )
        if routing_key == QueueNames.INGESTION:
            return (
                self.ingestion_queue.failed_name,
                {
                    **base,
                    "knowledge_base_id": message.get("knowledge_base_id"),
                    "files_processed": 0,
                    "files_downloaded": 0,
                    "course_results": course_results,
                },
            )
        return None

    def _handle_auth_error(
        self,
        method,
        body: bytes,
        error_msg: str,
        job_id: str | None = None,
        error_detail: str | None = None,
        error_kind: str | None = None,
        sync_error_code: str | None = None,
        *,
        course_results: list[CourseResult],
    ) -> None:
        """Immediately fail the job. error_detail carries the traceback; error_msg stays user-facing."""
        try:
            message = json.loads(body)

            if job_id is None:
                job_id = message.get("job_id")

            built = self._build_failure_payload(
                method.routing_key,
                message,
                job_id,
                error_msg,
                error_detail,
                error_kind,
                sync_error_code,
                course_results=course_results,
            )
            if built is not None:
                queue, payload = built
                self._require_mq_client().publish(queue, payload)

            logger.info(f"Published auth error for job_id={job_id}")

        except Exception as e:
            logger.error(f"Error in auth error handler: {e}")

    def _handle_error(
        self,
        method,
        body: bytes,
        job_id: str | None = None,
        error_msg: str = "Job failed",
        error_detail: str | None = None,
        *,
        course_results: list[CourseResult],
    ) -> None:
        """Publish to the failed queue. error_detail carries the traceback; error_msg stays generic."""
        try:
            message = json.loads(body)

            if job_id is None:
                job_id = message.get("job_id")

            logger.error(f"Job failed (job_id={job_id}). Moving to failed queue.")

            built = self._build_failure_payload(
                method.routing_key,
                message,
                job_id,
                error_msg,
                error_detail,
                course_results=course_results,
            )
            if built is not None:
                queue, payload = built
                self._require_mq_client().publish(queue, payload)

        except Exception as e:
            logger.error(f"Error in error handler: {e}")

    def start(self) -> None:
        try:
            logger.info("Starting worker...")
            # archives left by a crashed export
            empty_directory(Path(self.config.export_tmp_dir))
            self._connect_rabbitmq()
            mq_client = self._require_mq_client()

            mq_client.consume(
                self.content_sync_queue.name, self.process_content_sync_message
            )
            mq_client.consume(self.ingestion_queue.name, self.process_ingestion_message)
            mq_client.consume(
                self.metadata_sync_queue.name, self.process_metadata_sync_message
            )
            mq_client.consume(self.export_queue.name, self.process_export_message)

            logger.info(
                "Worker started. Listening on: %s, %s, %s, %s",
                self.content_sync_queue.name,
                self.ingestion_queue.name,
                self.metadata_sync_queue.name,
                self.export_queue.name,
            )
            mq_client.start_consuming()

        except KeyboardInterrupt:
            logger.info("Worker stopped by user")
        except Exception as e:
            logger.critical(f"Worker failed: {e}")
            sys.exit(1)
