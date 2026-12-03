"""Worker progress messages drive the pending -> running transition.

Workers only publish progress once they have claimed a job, so the first
message marks it started; that is what arms the running-job stale reaper and
records started_at. Outcome messages arrive on other queues, so a progress
message can land after the job already finished.
"""

from faststream.rabbit import TestRabbitBroker
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from app.api_v2.deps import get_db
from app.api_v2.routes.workers import handle_progress_update, progress_update_queue
from app.core.broker import broker
from app.main import fastapi_app
from app.models.enums import JobStatus, JobType
from app.models.tables import Job, JobEvent, User
from app.repositories.job import JobRepository


async def test_first_progress_message_starts_a_pending_job(
    db: Session, test_user: User
) -> None:
    job = JobRepository(db).create_job(job_type=JobType.INGESTION, user_id=test_user.id)

    await handle_progress_update(
        {"job_id": str(job.id), "message": "Starting ingestion"}, db
    )

    db.refresh(job)
    assert job.status == JobStatus.RUNNING.value
    assert job.started_at is not None
    assert job.progress_message == "Starting ingestion"


async def test_progress_message_published_on_the_queue_starts_a_pending_job(
    db: Session, test_user: User
) -> None:
    """A queued message reaches the handler through FastStreamAPI, which
    resolves the handler's FastAPI dependencies (here the DB session)."""
    job = JobRepository(db).create_job(job_type=JobType.INGESTION, user_id=test_user.id)
    # Starting the broker rebinds every handler to the FastAPI-wrapped call and
    # stopping it does not undo that, so the other tests could no longer call
    # handlers directly. Save the direct calls and put them back afterwards.
    handlers = [call.handler for sub in broker.subscribers for call in sub.calls]
    direct_calls = [handler._composed_call for handler in handlers]
    fastapi_app.dependency_overrides[get_db] = lambda: db
    try:
        async with TestRabbitBroker(broker) as test_broker:
            await test_broker.publish(
                {"job_id": str(job.id), "message": "Starting ingestion"},
                queue=progress_update_queue,
            )
    finally:
        fastapi_app.dependency_overrides.clear()
        for handler, direct_call in zip(handlers, direct_calls, strict=True):
            handler._composed_call = direct_call

    db.refresh(job)
    assert job.status == JobStatus.RUNNING.value
    assert job.progress_message == "Starting ingestion"


async def test_late_progress_message_does_not_reopen_a_completed_job(
    db: Session, test_user: User
) -> None:
    job_repo = JobRepository(db)
    job = job_repo.create_job(job_type=JobType.INGESTION, user_id=test_user.id)
    job_repo.complete_job(job.id, result_summary=None)

    await handle_progress_update(
        {"job_id": str(job.id), "message": "Starting ingestion"}, db
    )

    db.refresh(job)
    assert job.status == JobStatus.COMPLETED.value
    assert job.started_at is None


def test_two_racing_progress_messages_start_the_job_once(
    db: Session, test_engine: Engine, test_user: User
) -> None:
    job = JobRepository(db).create_job(job_type=JobType.INGESTION, user_id=test_user.id)
    with Session(test_engine) as other:
        # the second handler read the job while it was still pending
        stale = other.get(Job, job.id)
        assert stale is not None and stale.status == JobStatus.PENDING.value

        assert JobRepository(db).start_job(job.id) is not None
        assert JobRepository(other).start_job(job.id) is None

    starts = db.exec(
        select(JobEvent).where(
            col(JobEvent.job_id) == job.id,
            col(JobEvent.new_status) == JobStatus.RUNNING.value,
        )
    ).all()
    assert len(starts) == 1
