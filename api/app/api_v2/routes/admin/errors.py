"""Admin error timeline: failed jobs, failed files and failed chat completions."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Query

from app.api_v2.deps import AdminUser, SessionDep
from app.models.enums import ChatEndpoint, ChatErrorKind
from app.models.tables import Chatbot
from app.repositories.chat_error import ChatCompletionErrorRepository
from app.services.admin_errors_service import (
    chatbots_by_id,
    chatbots_by_knowledge_base,
    list_failed_files,
    list_failed_jobs,
    summarize_errors,
)

from .router import router
from .schemas import (
    ChatbotRef,
    ChatErrorResponse,
    ErrorsResponse,
    ErrorSummaryResponse,
    FileErrorResponse,
    JobErrorResponse,
)


def _chatbot_ref(chatbot: Chatbot | None) -> ChatbotRef | None:
    return ChatbotRef(id=chatbot.id, name=chatbot.name) if chatbot else None


@router.get("/admin/errors")
def get_errors(
    session: SessionDep,
    _user: AdminUser,
    hours: Annotated[int, Query(ge=1, le=24 * 60)],
    limit: Annotated[int, Query(ge=1, le=500)],
) -> ErrorsResponse:
    """Error counts and the latest errors of each source within ``hours``.

    Each list holds at most ``limit`` entries; the summary counts them all.
    """
    since = datetime.now(UTC) - timedelta(hours=hours)
    summary = summarize_errors(session, since)
    jobs = list_failed_jobs(session, since, limit)
    files = list_failed_files(session, since, limit)
    chats = ChatCompletionErrorRepository(session).list_since(since, limit)

    kb_chatbots = chatbots_by_knowledge_base(
        session,
        [j.knowledge_base_id for j in jobs if j.knowledge_base_id]
        + [job.knowledge_base_id for _, job in files if job.knowledge_base_id],
    )
    chat_chatbots = chatbots_by_id(session, [c.chatbot_id for c in chats])

    return ErrorsResponse(
        hours=hours,
        summary=ErrorSummaryResponse(
            job_failures=summary.job_failures,
            file_failures=summary.file_failures,
            chat_errors=summary.chat_errors,
            file_failures_by_code=summary.file_failures_by_code,
            chat_errors_by_kind={
                ChatErrorKind(kind): n
                for kind, n in summary.chat_errors_by_kind.items()
            },
        ),
        jobs=[
            JobErrorResponse(
                job_id=job.id,
                occurred_at=job.completed_at or job.created_at,
                job_type=job.job_type,
                status=job.status,
                error_message=job.error_message,
                knowledge_base_id=job.knowledge_base_id,
                chatbot=_chatbot_ref(
                    kb_chatbots.get(job.knowledge_base_id)
                    if job.knowledge_base_id
                    else None
                ),
            )
            for job in jobs
        ],
        files=[
            FileErrorResponse(
                id=job_file.id,
                job_id=job.id,
                occurred_at=job_file.updated_at,
                filename=job_file.filename,
                error_code=job_file.error_code,
                error_message=job_file.error_message,
                error_detail=job_file.error_detail,
                knowledge_base_id=job.knowledge_base_id,
                chatbot=_chatbot_ref(
                    kb_chatbots.get(job.knowledge_base_id)
                    if job.knowledge_base_id
                    else None
                ),
            )
            for job_file, job in files
        ],
        chats=[
            ChatErrorResponse(
                id=chat.id,
                occurred_at=chat.created_at,
                endpoint=ChatEndpoint(chat.endpoint),
                error_kind=ChatErrorKind(chat.error_kind),
                status_code=chat.status_code,
                exception_type=chat.exception_type,
                message=chat.message,
                duration_ms=chat.duration_ms,
                chatbot=_chatbot_ref(chat_chatbots.get(chat.chatbot_id)),
            )
            for chat in chats
        ],
    )
