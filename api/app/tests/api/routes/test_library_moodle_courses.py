"""Tests for the library Moodle course endpoints.

``GET /library/moodle/{id}/courses`` must serve the synced metadata from the
database without contacting Moodle - the live fetch happens only through the
explicit ``POST /library/moodle/{id}/courses/refresh`` endpoint.
"""

import json
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.library.moodle import (
    list_moodle_connection_courses,
    refresh_moodle_connection_courses,
)
from app.models.enums import SourceType
from app.models.tables import DataSource, MoodleCourse, MoodleDataSourceConfig, User


def _create_connection_with_courses(db: Session, user: User) -> DataSource:
    datasource = DataSource(
        name="Test Moodle",
        source_type=SourceType.MOODLE,
        owner_id=user.id,
    )
    db.add(datasource)
    db.commit()
    db.refresh(datasource)

    config = MoodleDataSourceConfig(
        datasource_id=datasource.id,
        domain="https://moodle.example.com",
        token="test-token",
    )
    db.add(config)
    db.commit()
    db.refresh(config)

    for course_id, course_name in [("2", "Zoology"), ("1", "Algebra")]:
        db.add(
            MoodleCourse(
                datasource_config_id=config.id,
                moodle_course_id=course_id,
                moodle_course_name=course_name,
                moodle_course_files=json.dumps({"metadata": {"total_files": 3}}),
                total_sections=2,
                total_activities=5,
            )
        )
    db.commit()
    db.refresh(datasource)
    return datasource


def test_courses_are_served_from_cache(db: Session, test_user: User) -> None:
    datasource = _create_connection_with_courses(db, test_user)

    response = list_moodle_connection_courses(datasource.id, db, test_user)

    assert response.total_courses == 2
    # sorted by course name, from the DB rows alone
    assert [c.course_name for c in response.courses] == ["Algebra", "Zoology"]
    assert response.courses[0].total_files == 3


def test_refresh_fetches_from_moodle_and_returns_courses(
    db: Session, test_user: User
) -> None:
    datasource = _create_connection_with_courses(db, test_user)
    moodle_service = MagicMock()

    response = refresh_moodle_connection_courses(
        datasource.id, db, test_user, moodle_service
    )

    moodle_service.refresh_datasource_courses.assert_called_once_with(db, datasource.id)
    assert response.total_courses == 2


def test_refresh_propagates_moodle_errors(db: Session, test_user: User) -> None:
    datasource = _create_connection_with_courses(db, test_user)
    moodle_service = MagicMock()
    moodle_service.refresh_datasource_courses.side_effect = HTTPException(
        status_code=503, detail="Failed to fetch courses from Moodle"
    )

    with pytest.raises(HTTPException) as exc_info:
        refresh_moodle_connection_courses(datasource.id, db, test_user, moodle_service)

    assert exc_info.value.status_code == 503
