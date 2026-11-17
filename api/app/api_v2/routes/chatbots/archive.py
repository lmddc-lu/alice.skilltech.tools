"""Chatbot archive endpoints: export a chatbot to a zip archive, and import
an archive as a new chatbot.

The sync worker builds the archive; the export routes only start the export
job, report it and stream the result, and are reserved to the chatbot owner.
Import runs in the request: the blocking work happens in the thread pool,
then the new chatbot's indexing is triggered on the event loop.
"""

import logging
from typing import BinaryIO
from uuid import UUID

from fastapi import File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from app.api_v2.deps import SessionDep, UserDep
from app.api_v2.file_streaming import content_disposition
from app.core.broker import broker
from app.core.config import settings
from app.core.db import engine
from app.core.metrics import (
    ARCHIVE_DIRECTION_IMPORT,
    CHATBOT_ARCHIVE_BYTES,
    CHATBOT_ARCHIVE_IMPORTS,
    IMPORT_OUTCOME_CREATED,
    IMPORT_OUTCOME_FAILED,
    IMPORT_OUTCOME_REJECTED_INVALID,
    IMPORT_OUTCOME_REJECTED_TOO_LARGE,
)
from app.core.rate_limit import limiter
from app.core.storage import StorageManager
from app.models.enums import ArchiveErrorCode, JobStatus
from app.models.tables import Chatbot, User
from app.repositories.chatbot import ChatbotRepository
from app.services.access_service import AccessService
from app.services.chatbot_archive_format import IMPORT_MAX_ARCHIVE_BYTES
from app.services.chatbot_export_service import (
    ChatbotExportService,
    ExportAlreadyRunning,
    ExportBlocked,
    ExportPublishFailed,
    archive_available,
    archive_expires_at,
    export_params,
    export_summary,
    is_over_import_cap,
)
from app.services.chatbot_import_service import (
    ImportOutcome,
    ImportRejected,
    import_archive,
)
from app.services.indexing_service import IndexingService

from .router import router
from .schemas import (
    ArchiveJobErrorDetail,
    ArchiveTooLargeDetail,
    ChatbotExportStatus,
    ChatbotImportResponse,
    CoursesNeverSyncedDetail,
    ExportStartedResponse,
    ImportRejectedDetail,
)

logger = logging.getLogger(__name__)


def _owned_chatbot(session: Session, chatbot_id: UUID, user: User) -> Chatbot:
    chatbot = ChatbotRepository(session).get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    AccessService.verify_ownership(chatbot, user)
    return chatbot


def _job_error(status_code: int, code: ArchiveErrorCode, job_id: UUID) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail=ArchiveJobErrorDetail(code=code, job_id=job_id).model_dump(mode="json"),
    )


@router.post("/chatbots/{chatbot_id}/export", status_code=202)
@limiter.limit("10/minute")
async def start_chatbot_export(
    request: Request,
    chatbot_id: UUID,
    session: SessionDep = None,  # type: ignore[assignment]
    user: UserDep = None,  # type: ignore[assignment]
) -> ExportStartedResponse:
    """Start exporting a chatbot to a zip archive.

    409 export_already_running when an export of this chatbot is pending or
    running, 409 courses_never_synced when a selected Moodle course has no
    cache to export, 503 export_publish_failed when the job could not be
    queued.
    """
    chatbot = _owned_chatbot(session, chatbot_id, user)
    result = await ChatbotExportService(session, broker).start_export(chatbot)

    if isinstance(result, ExportAlreadyRunning):
        raise _job_error(409, ArchiveErrorCode.EXPORT_ALREADY_RUNNING, result.job_id)
    if isinstance(result, ExportBlocked):
        raise HTTPException(
            status_code=409,
            detail=CoursesNeverSyncedDetail(
                code=ArchiveErrorCode.COURSES_NEVER_SYNCED, courses=result.courses
            ).model_dump(mode="json"),
        )
    if isinstance(result, ExportPublishFailed):
        raise _job_error(503, ArchiveErrorCode.EXPORT_PUBLISH_FAILED, result.job_id)
    return ExportStartedResponse(job_id=result.job_id)


@router.get("/chatbots/{chatbot_id}/exports/latest")
def get_latest_chatbot_export(
    chatbot_id: UUID, session: SessionDep, user: UserDep
) -> ChatbotExportStatus:
    """The chatbot's most recent export, or 404 when it has none."""
    chatbot = _owned_chatbot(session, chatbot_id, user)
    job = ChatbotExportService(session, broker).latest_export(chatbot)
    if job is None:
        raise HTTPException(status_code=404, detail="Chatbot has no export")

    summary = export_summary(job)
    completed = job.status == JobStatus.COMPLETED.value
    size_bytes = summary.size_bytes if completed else None
    return ChatbotExportStatus(
        job_id=job.id,
        status=JobStatus(job.status),
        progress_message=job.progress_message,
        created_at=job.created_at,
        completed_at=job.completed_at,
        size_bytes=size_bytes,
        over_import_cap=(
            is_over_import_cap(size_bytes) if size_bytes is not None else None
        ),
        archive_available=archive_available(job),
        expires_at=archive_expires_at(job, settings.EXPORT_RETENTION_HOURS),
        error_code=summary.error_code,
        error_message=job.error_message,
    )


@router.get("/chatbots/{chatbot_id}/exports/{job_id}/download")
def download_chatbot_export(
    chatbot_id: UUID, job_id: UUID, session: SessionDep, user: UserDep
) -> StreamingResponse:
    """Stream an export's archive. 404 for a job that is not an export of
    this chatbot, 409 export_not_ready before it completes, 410
    archive_deleted once the archive is gone."""
    chatbot = _owned_chatbot(session, chatbot_id, user)
    job = ChatbotExportService(session, broker).find_export(chatbot, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Export not found")
    if job.status != JobStatus.COMPLETED.value:
        raise _job_error(409, ArchiveErrorCode.EXPORT_NOT_READY, job.id)

    params = export_params(job)
    storage = StorageManager()
    if not archive_available(job) or not storage.file_exists(params.archive_key):
        raise _job_error(410, ArchiveErrorCode.ARCHIVE_DELETED, job.id)

    try:
        response = storage.client.get_object(
            bucket_name=storage.bucket_name, object_name=params.archive_key
        )
    except Exception as e:
        logger.error(
            "Failed to open export archive",
            extra={"job_id": str(job.id), "archive_key": params.archive_key},
        )
        raise HTTPException(
            status_code=500, detail="Failed to retrieve the archive"
        ) from e

    headers = {
        "Content-Disposition": content_disposition(params.archive_name, "attachment"),
        "X-Content-Type-Options": "nosniff",
    }
    size_bytes = export_summary(job).size_bytes
    if size_bytes is not None:
        headers["Content-Length"] = str(size_bytes)
    return StreamingResponse(
        response.stream(), media_type="application/zip", headers=headers
    )


def _spooled_size(upload: UploadFile) -> int:
    """Size of the received upload, from its spooled file."""
    upload.file.seek(0, 2)
    size = upload.file.tell()
    upload.file.seek(0)
    return size


def _import_in_own_session(archive: BinaryIO, user_id: UUID) -> ImportOutcome:
    """Run the import in the thread pool, with its own database session."""
    with Session(engine) as session:
        user = session.get(User, user_id)
        if user is None:
            raise ValueError(f"User {user_id} not found for the import")
        return import_archive(session, archive, user)


@router.post("/chatbots/import", status_code=201)
@limiter.limit("10/minute")
async def import_chatbot_archive(
    request: Request,
    archive: UploadFile = File(...),
    session: SessionDep = None,  # type: ignore[assignment]
    user: UserDep = None,  # type: ignore[assignment]
) -> ChatbotImportResponse:
    """Import a chatbot archive as a new private chatbot of the caller.

    413 archive_too_large over the 100 MiB cap; 422 with the problems when
    the archive or any item is refused, having written nothing; 500 when
    creation fails, after undoing what it created. A reindex that cannot be
    started still returns 201, with reindex_started false.
    """
    size = _spooled_size(archive)
    if size > IMPORT_MAX_ARCHIVE_BYTES:
        CHATBOT_ARCHIVE_IMPORTS.labels(outcome=IMPORT_OUTCOME_REJECTED_TOO_LARGE).inc()
        raise HTTPException(
            status_code=413,
            detail=ArchiveTooLargeDetail(
                code=ArchiveErrorCode.ARCHIVE_TOO_LARGE,
                size_bytes=size,
                limit_bytes=IMPORT_MAX_ARCHIVE_BYTES,
            ).model_dump(mode="json"),
        )

    try:
        outcome = await run_in_threadpool(_import_in_own_session, archive.file, user.id)
    except Exception:
        CHATBOT_ARCHIVE_IMPORTS.labels(outcome=IMPORT_OUTCOME_FAILED).inc()
        raise
    if isinstance(outcome, ImportRejected):
        CHATBOT_ARCHIVE_IMPORTS.labels(outcome=IMPORT_OUTCOME_REJECTED_INVALID).inc()
        raise HTTPException(
            status_code=422,
            detail=ImportRejectedDetail(problems=outcome.problems).model_dump(
                mode="json"
            ),
        )

    CHATBOT_ARCHIVE_IMPORTS.labels(outcome=IMPORT_OUTCOME_CREATED).inc()
    CHATBOT_ARCHIVE_BYTES.labels(direction=ARCHIVE_DIRECTION_IMPORT).observe(size)
    chatbot = ChatbotRepository(session).get(outcome.chatbot_id)
    if chatbot is None:
        raise HTTPException(status_code=500, detail="Imported chatbot not found")
    started, error = await IndexingService(broker).trigger_reindex_safe(
        session, chatbot.knowledge_base_id, user, False, chatbot.force_ocr
    )
    return ChatbotImportResponse(
        chatbot_id=chatbot.id,
        report=outcome.report.model_copy(
            update={"reindex_started": started, "reindex_error": error}
        ),
    )
