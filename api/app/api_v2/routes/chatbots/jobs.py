"""Indexing-job control endpoints: trigger, cancel, and inspect status."""

import logging
from uuid import UUID

from fastapi import HTTPException

from app.api_v2.deps import ChatbotServiceDep, SessionDep, UserDep
from app.core.broker import broker
from app.models.enums import (
    JobFileErrorCode,
    JobFileState,
    JobStatus,
    KnowledgeBaseStatus,
    ReindexFrequency,
)
from app.models.schemas import DetailedChatbotResponse, ReindexSchedule
from app.repositories.chatbot import ChatbotRepository
from app.repositories.job import JobRepository
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.services.access_service import AccessService
from app.services.chatbot_service import build_reindex_schedule
from app.services.index_manifest import upgrade_available
from app.services.indexing_service import IndexingService
from app.services.scheduler_service import scheduler_service

from .router import router
from .schemas import (
    ChatbotJobFile,
    ChatbotJobStatusResponse,
    JobProgressInfo,
    ReindexScheduleRequest,
    reindex_schedule_rule_error,
)

logger = logging.getLogger(__name__)


@router.post("/chatbots/{chatbot_id}/reindex")
async def reindex_chatbot(
    chatbot_id: UUID,
    session: SessionDep,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
    force: bool = False,
) -> DetailedChatbotResponse:
    """Manually trigger re-indexing of a chatbot's knowledge base.

    Incremental by default (unchanged files are skipped); pass force=true
    to rebuild the collection from scratch.
    """
    chatbot_repo = ChatbotRepository(session)
    indexing_service = IndexingService(router.broker)

    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    try:
        result = await indexing_service.trigger_reindex(
            session=session,
            knowledge_base_id=chatbot.knowledge_base_id,
            user=user,
            force=force,
            force_ocr=chatbot.force_ocr,
        )
        logger.info(f"Started manual re-indexing for chatbot {chatbot_id}")

    session.refresh(chatbot)
    return chatbot_service.build_detailed_response(chatbot)


@router.post("/chatbots/{chatbot_id}/cancel-indexing")
async def cancel_chatbot_indexing(
    chatbot_id: UUID,
    session: SessionDep,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> DetailedChatbotResponse:
    """Cancel the active indexing job for a chatbot and set its status to error.

    Returns the updated chatbot, with last_sync_error set to cancelled.
    """
    chatbot_repo = ChatbotRepository(session)
    indexing_service = IndexingService(router.broker)

    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    kb_repo = KnowledgeBaseRepository(session)
    kb = kb_repo.get(chatbot.knowledge_base_id)
    if not kb or kb.status != KnowledgeBaseStatus.PROCESSING:
        raise HTTPException(
            status_code=409, detail="Chatbot is not currently processing"
        )

    job_repo = JobRepository(session)
    active_job = job_repo.get_active_for_knowledge_base(chatbot.knowledge_base_id)
    if active_job:
        await indexing_service.cancel_job(session, active_job.id)

    # set KB to error so the owner can retry later
    kb.status = KnowledgeBaseStatus.ERROR
    kb.last_sync_error = SyncErrorCode.CANCELLED
    session.commit()

    return chatbot_service.build_detailed_response(chatbot)


@router.get("/chatbots/{chatbot_id}/reindex-schedule")
def get_reindex_schedule(
    chatbot_id: UUID, session: SessionDep, user: UserDep
) -> ReindexSchedule:
    """Return the current weekly reindex schedule for a chatbot."""
    chatbot_repo = ChatbotRepository(session)
    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)
    return build_reindex_schedule(chatbot)


@router.put("/chatbots/{chatbot_id}/reindex-schedule")
def set_reindex_schedule(
    chatbot_id: UUID,
    payload: ReindexScheduleRequest,
    session: SessionDep,
    user: UserDep,
) -> ReindexSchedule:
    """Create, update, or disable a chatbot's reindex schedule.

    When ``enabled`` is True, ``frequency`` and ``hour`` are required;
    weekly also needs ``day_of_week``, monthly needs ``day_of_month``.
    """
    chatbot_repo = ChatbotRepository(session)
    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    if payload.enabled:
        if payload.frequency is None or payload.hour is None:
            raise HTTPException(
                status_code=400,
                detail="frequency and hour are required when enabling a schedule",
            )
        if payload.frequency == ReindexFrequency.WEEKLY and payload.day_of_week is None:
            raise HTTPException(
                status_code=400,
                detail="day_of_week is required for weekly frequency",
            )
        if (
            payload.frequency == ReindexFrequency.MONTHLY
            and payload.day_of_month is None
        ):
            raise HTTPException(
                status_code=400,
                detail="day_of_month is required for monthly frequency",
            )
        # scheduled reindex only makes sense for remote sources that
        # can drift. file/free-text KBs are reingested on every edit.
        if not IndexingService._get_moodle_datasource_ids(
            session, chatbot.knowledge_base_id
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    "Scheduled reindex requires at least one Moodle datasource "
                    "on the chatbot's knowledge base"
                ),
            )
        chatbot.reindex_schedule_enabled = True
        chatbot.reindex_schedule_frequency = payload.frequency.value
        # clear the field that doesn't apply to the chosen frequency
        if payload.frequency == ReindexFrequency.WEEKLY:
            chatbot.reindex_schedule_day_of_week = payload.day_of_week
            chatbot.reindex_schedule_day_of_month = None
        else:
            chatbot.reindex_schedule_day_of_month = payload.day_of_month
            chatbot.reindex_schedule_day_of_week = None
        chatbot.reindex_schedule_hour = payload.hour
        chatbot.reindex_schedule_minute = payload.minute
    else:
        chatbot.reindex_schedule_enabled = False

    session.commit()
    session.refresh(chatbot)

    if chatbot.reindex_schedule_enabled:
        try:
            scheduler_service.schedule_chatbot_reindex(
                chatbot.id,
                frequency=chatbot.reindex_schedule_frequency,  # type: ignore[arg-type]
                hour=chatbot.reindex_schedule_hour,  # type: ignore[arg-type]
                minute=chatbot.reindex_schedule_minute,
                day_of_week=chatbot.reindex_schedule_day_of_week,
                day_of_month=chatbot.reindex_schedule_day_of_month,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    else:
        scheduler_service.unschedule_chatbot_reindex(chatbot.id)

    return build_reindex_schedule(chatbot)


@router.delete("/chatbots/{chatbot_id}/reindex-schedule")
def delete_reindex_schedule(
    chatbot_id: UUID, session: SessionDep, user: UserDep
) -> ReindexSchedule:
    """Disable a chatbot's weekly reindex schedule."""
    chatbot_repo = ChatbotRepository(session)
    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    chatbot.reindex_schedule_enabled = False
    session.commit()
    session.refresh(chatbot)

    scheduler_service.unschedule_chatbot_reindex(chatbot.id)
    return _build_reindex_schedule_response(chatbot)


@router.get("/chatbots/{chatbot_id}/job-status")
def get_chatbot_job_status(
    chatbot_id: UUID, session: SessionDep, user: UserDep
) -> ChatbotJobStatusResponse:
    """Get the current job status for a chatbot's knowledge base."""
    chatbot_repo = ChatbotRepository(session)
    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    job_repo = JobRepository(session)
    job = job_repo.get_latest_for_knowledge_base(chatbot.knowledge_base_id)

    if not job:
        return ChatbotJobStatusResponse(
            status=None,
            phase=None,
            progress=None,
            files=[],
            created_at=None,
            started_at=None,
        )

    return ChatbotJobStatusResponse(
        status=JobStatus(job.status),
        phase="waiting_metadata" if job_repo.get_deferred_state(job) else None,
        progress=JobProgressInfo(
            current=job.progress_current,
            total=job.progress_total,
            percentage=job_repo.get_progress_percentage(job),
            message=job.progress_message,
        ),
        files=[
            ChatbotJobFile(
                id=jf.id,
                external_file_id=jf.external_file_id,
                filename=jf.filename,
                state=JobFileState(jf.state),
                error_message=jf.error_message,
                error_code=JobFileErrorCode(jf.error_code) if jf.error_code else None,
                created_at=jf.created_at,
                updated_at=jf.updated_at,
            )
            for jf in job_repo.get_job_files(job.id)
        ],
        created_at=job.created_at,
        started_at=job.started_at,
    )
