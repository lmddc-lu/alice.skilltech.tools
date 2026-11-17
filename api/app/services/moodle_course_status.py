"""Per-course Moodle content status, written from the worker's course results.

Content sync and ingestion messages carry ``course_results``: one entry per
selected Moodle course with the outcome of its cache refresh. This module is
the only writer of ``MoodleCourse.content_sync_status``,
``content_last_sync`` and ``content_sync_error``. A message without the
field comes from an older worker and changes nothing.
"""

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlmodel import Session, col, select

from app.models.enums import CourseSyncOutcome, CourseSyncState
from app.models.tables import MoodleCourse, MoodleDataSourceConfig

logger = logging.getLogger(__name__)

ABSENT_COURSE_ERROR = "course no longer in the Moodle export"


class CourseResult(BaseModel):
    """One entry of a worker message's ``course_results``."""

    datasource_id: UUID
    course_id: str
    outcome: CourseSyncOutcome
    error: str | None


def apply_course_results(session: Session, message: dict[str, Any]) -> None:
    """Write each course's content status from ``message["course_results"]``.

    Invalid entries and entries with no matching course are skipped and
    logged; the others are applied in one commit.
    """
    if "course_results" not in message:
        return
    entries = message["course_results"]
    if not isinstance(entries, list):
        logger.warning(
            "Skipping course_results that is not a list",
            extra={
                "job_id": message.get("job_id"),
                "course_results_type": type(entries).__name__,
            },
        )
        return

    now = datetime.now(UTC)
    for entry in entries:
        try:
            result = CourseResult.model_validate(entry)
        except ValidationError as e:
            logger.warning(
                "Skipping invalid course result",
                extra={"job_id": message.get("job_id"), "error": str(e)},
            )
            continue

        course = _find_course(session, result.datasource_id, result.course_id)
        if course is None:
            logger.warning(
                "Skipping course result with no matching course",
                extra={
                    "job_id": message.get("job_id"),
                    "datasource_id": str(result.datasource_id),
                    "course_id": result.course_id,
                },
            )
            continue

        if result.outcome in (
            CourseSyncOutcome.DOWNLOADED,
            CourseSyncOutcome.UNCHANGED,
        ):
            course.content_sync_status = CourseSyncState.CONTENT_SYNCED
            course.content_last_sync = now
            course.content_sync_error = None
        elif result.outcome == CourseSyncOutcome.FAILED:
            course.content_sync_status = CourseSyncState.ERROR
            course.content_sync_error = result.error
        else:
            course.content_sync_status = CourseSyncState.ERROR
            course.content_sync_error = ABSENT_COURSE_ERROR
    session.commit()


def _find_course(
    session: Session, datasource_id: UUID, course_id: str
) -> MoodleCourse | None:
    statement = (
        select(MoodleCourse)
        .join(
            MoodleDataSourceConfig,
            col(MoodleCourse.datasource_config_id) == col(MoodleDataSourceConfig.id),
        )
        .where(
            MoodleDataSourceConfig.datasource_id == datasource_id,
            MoodleCourse.moodle_course_id == course_id,
        )
    )
    return session.exec(statement).first()
