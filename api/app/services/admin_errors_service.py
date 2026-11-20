"""Queries behind the admin error timeline: failed jobs, failed files, chat errors.

Jobs are dated by ``created_at`` like the job stats, since a stalled job has
no ``completed_at``. Files are dated by their last update, which is when
they failed.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func
from sqlmodel import Session, col, select

from app.models.enums import JobFileState, JobStatus
from app.models.tables import Chatbot, ChatCompletionError, Job, JobFile

_FAILED_JOB_STATUSES = (JobStatus.FAILED.value, JobStatus.STALLED.value)


@dataclass(frozen=True)
class ErrorSummary:
    job_failures: int
    file_failures: int
    chat_errors: int
    file_failures_by_code: dict[str, int]
    chat_errors_by_kind: dict[str, int]


def summarize_errors(session: Session, since: datetime) -> ErrorSummary:
    """Error counts since ``since``. Files without an error code count as ``unknown``."""
    job_failures = session.exec(
        select(func.count(col(Job.id))).where(
            col(Job.status).in_(_FAILED_JOB_STATUSES),
            col(Job.created_at) >= since,
        )
    ).one()
    file_rows = session.exec(
        select(JobFile.error_code, func.count(col(JobFile.id)))
        .where(
            JobFile.state == JobFileState.FAILED.value,
            col(JobFile.updated_at) >= since,
        )
        .group_by(col(JobFile.error_code))
    ).all()
    chat_rows = session.exec(
        select(ChatCompletionError.error_kind, func.count(col(ChatCompletionError.id)))
        .where(col(ChatCompletionError.created_at) >= since)
        .group_by(col(ChatCompletionError.error_kind))
    ).all()

    file_by_code = {code or "unknown": int(n) for code, n in file_rows}
    chat_by_kind = {kind: int(n) for kind, n in chat_rows}
    return ErrorSummary(
        job_failures=int(job_failures),
        file_failures=sum(file_by_code.values()),
        chat_errors=sum(chat_by_kind.values()),
        file_failures_by_code=file_by_code,
        chat_errors_by_kind=chat_by_kind,
    )


def list_failed_jobs(session: Session, since: datetime, limit: int) -> list[Job]:
    """Failed and stalled jobs created since ``since``, newest first."""
    return list(
        session.exec(
            select(Job)
            .where(
                col(Job.status).in_(_FAILED_JOB_STATUSES),
                col(Job.created_at) >= since,
            )
            .order_by(col(Job.created_at).desc())
            .limit(limit)
        )
    )


def list_failed_files(
    session: Session, since: datetime, limit: int
) -> list[tuple[JobFile, Job]]:
    """Files that failed since ``since`` with their job, newest first."""
    rows = session.exec(
        select(JobFile, Job)
        .join(Job, col(Job.id) == col(JobFile.job_id))
        .where(
            JobFile.state == JobFileState.FAILED.value,
            col(JobFile.updated_at) >= since,
        )
        .order_by(col(JobFile.updated_at).desc())
        .limit(limit)
    ).all()
    return [(job_file, job) for job_file, job in rows]


def chatbots_by_knowledge_base(
    session: Session, knowledge_base_ids: Iterable[UUID]
) -> dict[UUID, Chatbot]:
    """One chatbot per KB id, to name the KB in the timeline."""
    ids = set(knowledge_base_ids)
    if not ids:
        return {}
    chatbots = session.exec(
        select(Chatbot).where(col(Chatbot.knowledge_base_id).in_(ids))
    ).all()
    return {chatbot.knowledge_base_id: chatbot for chatbot in chatbots}


def chatbots_by_id(
    session: Session, chatbot_ids: Iterable[UUID]
) -> dict[UUID, Chatbot]:
    ids = set(chatbot_ids)
    if not ids:
        return {}
    chatbots = session.exec(select(Chatbot).where(col(Chatbot.id).in_(ids))).all()
    return {chatbot.id: chatbot for chatbot in chatbots}
