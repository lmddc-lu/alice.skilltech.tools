"""Tests for cancelling indexing jobs through IndexingService.

A user cancel and the cancel of the running job by a new reindex share one
transition: cancelled status, a status_change event, the terminal metrics,
and a broadcast on the job_cancellations exchange so workers stop.
"""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import Session

from app.api_v2.routes.monitoring import cancel_job as admin_cancel_job
from app.core.broker import broker as shared_broker
from app.core.metrics import JOB_FAILURES, JOBS_COMPLETED
from app.models.enums import JobStatus, JobType, KnowledgeBaseStatus, SyncErrorCode
from app.models.tables import Job, User
from app.repositories.job import JobRepository
from app.services.indexing_service import IndexingService, _cancel_exchange
from app.services.knowledgebase_service import KnowledgebaseService
from app.tests.supervised_factories import make_chatbot


def _cancelled_count() -> float:
    return float(
        JOBS_COMPLETED.labels(
            job_type=JobType.INGESTION.value, status=JobStatus.CANCELLED.value
        )._value.get()
    )


def _failure_count() -> float:
    return sum(
        sample.value
        for metric in JOB_FAILURES.collect()
        for sample in metric.samples
        if sample.name.endswith("_total")
    )


def _assert_cancelled(
    db: Session, job: Job, broker: AsyncMock, reason: str, before: float
) -> None:
    db.refresh(job)
    assert job.status == JobStatus.CANCELLED.value
    assert job.error_message == reason
    assert job.completed_at is not None
    events = JobRepository(db).get_job_events(job.id)
    assert ("status_change", JobStatus.CANCELLED.value) in [
        (e.event_type, e.new_status) for e in events
    ]
    assert _cancelled_count() == before + 1
    broker.publish.assert_any_await(
        json.dumps({"job_id": str(job.id)}), exchange=_cancel_exchange
    )


async def test_user_cancel_records_and_broadcasts(db: Session, test_user: User) -> None:
    job = JobRepository(db).create_job(job_type=JobType.INGESTION, user_id=test_user.id)
    broker = AsyncMock()
    before = _cancelled_count()

    reason = "Job cancelled by user"

    assert await IndexingService(broker).cancel_job(db, job.id, reason) is True

    _assert_cancelled(db, job, broker, reason, before)
    # a finalized job is left alone
    assert await IndexingService(broker).cancel_job(db, job.id, reason) is False
    assert _cancelled_count() == before + 1


async def test_reindex_cancels_the_active_job_the_same_way(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    chatbot = make_chatbot(db, test_user)
    job = JobRepository(db).create_job(
        job_type=JobType.INGESTION,
        user_id=test_user.id,
        knowledge_base_id=chatbot.knowledge_base_id,
    )

    monkeypatch.setattr(
        KnowledgebaseService,
        "prepare_haystack_sync",
        MagicMock(return_value={"sync_job": {}}),
    )
    broker = AsyncMock()
    before = _cancelled_count()

    await IndexingService(broker).trigger_reindex(
        db, chatbot.knowledge_base_id, test_user, force=False, force_ocr=False
    )

    _assert_cancelled(db, job, broker, "Cancelled: new ingestion triggered", before)


async def test_admin_cancel_records_and_broadcasts(
    db: Session, test_user: User, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    chatbot = make_chatbot(db, test_user)
    kb = chatbot.knowledge_base
    kb.status = KnowledgeBaseStatus.PROCESSING
    db.commit()
    job = JobRepository(db).create_job(
        job_type=JobType.INGESTION,
        user_id=test_user.id,
        knowledge_base_id=kb.id,
    )
    broker = AsyncMock()
    monkeypatch.setattr(shared_broker, "publish", broker.publish)
    before = _cancelled_count()
    failures_before = _failure_count()

    await admin_cancel_job(job.id, db, admin_user)

    _assert_cancelled(db, job, broker, "Job cancelled by administrator", before)
    # a cancel is not counted as a failure
    assert _failure_count() == failures_before
    # the worker skips cancelled jobs, so the route takes the KB out of PROCESSING
    db.refresh(kb)
    assert kb.status == KnowledgeBaseStatus.ERROR
    assert kb.last_sync_error == SyncErrorCode.CANCELLED
