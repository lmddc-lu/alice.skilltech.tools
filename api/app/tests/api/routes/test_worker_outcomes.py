"""Tests for the worker outcome messages.

Messages without a job_id are ignored with a warning. Content sync and
ingestion messages carry one result per Moodle course, which sets that
course's content status, also when the job itself was cancelled.
"""

import logging
import uuid
from datetime import UTC, datetime

import pytest
from sqlmodel import Session

from app.api_v2.routes.workers import (
    content_sync_complete,
    content_sync_failed,
    kb_sync_complete,
    kb_sync_failed,
)
from app.models.enums import (
    CourseSyncState,
    JobStatus,
    JobType,
    SourceType,
)
from app.models.tables import (
    DataSource,
    Job,
    MoodleCourse,
    MoodleDataSourceConfig,
    User,
)
from app.services.moodle_course_status import ABSENT_COURSE_ERROR

LAST_SYNC = datetime(2026, 10, 23, 6, 2, tzinfo=UTC)


async def test_completion_without_job_id_logs_a_warning(
    db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.api_v2.routes.workers"):
        await kb_sync_complete({"knowledge_base_id": "kb-1"}, db)

    warning = next(r for r in caplog.records if "without a valid job_id" in r.message)
    assert warning.levelno == logging.WARNING
    assert warning.__dict__["knowledge_base_id"] == "kb-1"


async def test_failure_without_job_id_logs_a_warning(
    db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.api_v2.routes.workers"):
        await kb_sync_failed({"knowledge_base_id": "kb-1", "error": "boom"}, db)

    warning = next(r for r in caplog.records if "without a valid job_id" in r.message)
    assert warning.levelno == logging.WARNING
    assert warning.__dict__["knowledge_base_id"] == "kb-1"


def _moodle_courses(
    db: Session, owner: User, course_ids: list[str]
) -> tuple[DataSource, dict[str, MoodleCourse]]:
    """A Moodle datasource whose courses all synced at LAST_SYNC."""
    datasource = DataSource(
        name="Moodle", source_type=SourceType.MOODLE, owner_id=owner.id
    )
    db.add(datasource)
    db.flush()
    config = MoodleDataSourceConfig(
        datasource_id=datasource.id, domain="https://moodle.example.org", token="t"
    )
    db.add(config)
    db.flush()
    courses = {
        course_id: MoodleCourse(
            datasource_config_id=config.id,
            moodle_course_id=course_id,
            moodle_course_name=f"Course {course_id}",
            moodle_course_files="{}",
            content_last_sync=LAST_SYNC,
            content_sync_status=CourseSyncState.CONTENT_SYNCED,
        )
        for course_id in course_ids
    }
    db.add_all(courses.values())
    db.commit()
    return datasource, courses


def _result(
    datasource: DataSource, course_id: str, outcome: str, error: str | None
) -> dict[str, str | None]:
    return {
        "datasource_id": str(datasource.id),
        "course_id": course_id,
        "outcome": outcome,
        "error": error,
    }


def _naive(value: datetime | None) -> datetime | None:
    # SQLite drops the timezone
    return value.replace(tzinfo=None) if value else None


async def test_course_results_set_each_course_status(
    db: Session, test_user: User
) -> None:
    datasource, courses = _moodle_courses(db, test_user, ["41", "42", "43", "44"])
    courses["42"].content_sync_status = CourseSyncState.ERROR
    courses["42"].content_sync_error = "old error"
    db.commit()

    await content_sync_complete(
        {
            "datasource_id": str(datasource.id),
            "course_results": [
                _result(datasource, "41", "downloaded", None),
                _result(datasource, "42", "unchanged", None),
                _result(datasource, "43", "failed", "MoodleAuthenticationError: x"),
                _result(datasource, "44", "absent", None),
            ],
        },
        db,
    )

    for course in courses.values():
        db.refresh(course)
    for synced in (courses["41"], courses["42"]):
        assert synced.content_sync_status == CourseSyncState.CONTENT_SYNCED
        assert synced.content_sync_error is None
        assert _naive(synced.content_last_sync) != _naive(LAST_SYNC)
    assert courses["43"].content_sync_status == CourseSyncState.ERROR
    assert courses["43"].content_sync_error == "MoodleAuthenticationError: x"
    assert _naive(courses["43"].content_last_sync) == _naive(LAST_SYNC)
    assert courses["44"].content_sync_status == CourseSyncState.ERROR
    assert courses["44"].content_sync_error == ABSENT_COURSE_ERROR
    assert _naive(courses["44"].content_last_sync) == _naive(LAST_SYNC)


async def test_message_without_course_results_changes_no_course(
    db: Session, test_user: User
) -> None:
    datasource, courses = _moodle_courses(db, test_user, ["41"])

    await content_sync_failed(
        {"datasource_id": str(datasource.id), "error": "boom"}, db
    )

    db.refresh(courses["41"])
    assert courses["41"].content_sync_status == CourseSyncState.CONTENT_SYNCED
    assert _naive(courses["41"].content_last_sync) == _naive(LAST_SYNC)


async def test_cancelled_job_course_results_are_applied(
    db: Session, test_user: User
) -> None:
    datasource, courses = _moodle_courses(db, test_user, ["41"])
    job = Job(
        job_type=JobType.INGESTION,
        status=JobStatus.CANCELLED,
        user_id=test_user.id,
        knowledge_base_id=uuid.uuid4(),
    )
    db.add(job)
    db.commit()

    await kb_sync_failed(
        {
            "job_id": str(job.id),
            "knowledge_base_id": str(job.knowledge_base_id),
            "error": "MoodleAuthenticationError: x",
            "course_results": [
                _result(datasource, "41", "failed", "MoodleAuthenticationError: x")
            ],
        },
        db,
    )

    db.refresh(courses["41"])
    db.refresh(job)
    assert job.status == JobStatus.CANCELLED
    assert courses["41"].content_sync_status == CourseSyncState.ERROR
    assert courses["41"].content_sync_error == "MoodleAuthenticationError: x"


async def test_invalid_course_result_is_skipped(db: Session, test_user: User) -> None:
    datasource, courses = _moodle_courses(db, test_user, ["41", "42"])

    await content_sync_failed(
        {
            "datasource_id": str(datasource.id),
            "error": "boom",
            "course_results": [
                _result(datasource, "41", "vanished", None),
                _result(datasource, "42", "failed", "StorageListingError: x"),
            ],
        },
        db,
    )

    for course in courses.values():
        db.refresh(course)
    assert courses["41"].content_sync_status == CourseSyncState.CONTENT_SYNCED
    assert courses["42"].content_sync_status == CourseSyncState.ERROR
