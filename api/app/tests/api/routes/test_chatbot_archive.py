"""Tests for the chatbot export endpoints and the export outcome messages.

Export is refused at the click for a selected Moodle course with no cache,
and while another export of the chatbot runs. An export job carries no
knowledge_base_id, so the indexing status and cancel paths never see it.
The worker's completion and failure messages drive the latest-export state
and the download.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.chatbots.archive import (
    download_chatbot_export,
    get_latest_chatbot_export,
    start_chatbot_export,
)
from app.api_v2.routes.chatbots.jobs import (
    cancel_chatbot_indexing,
    get_chatbot_job_status,
)
from app.api_v2.routes.chatbots.schemas import ExportStartedResponse
from app.api_v2.routes.workers import export_job_complete, export_job_failed
from app.core.broker import broker as shared_broker
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.storage import StorageManager
from app.models.enums import (
    CourseSyncState,
    FileStatus,
    JobStatus,
    KnowledgeBaseStatus,
    SourceType,
)
from app.models.tables import (
    Chatbot,
    DataSource,
    Job,
    KnowledgeBaseDatasourceLink,
    MoodleCourse,
    MoodleDataSourceConfig,
    UploadedFile,
    User,
)
from app.repositories.job import JobRepository
from app.services.chatbot_archive_format import IMPORT_MAX_ARCHIVE_BYTES
from app.services.chatbot_archive_models import ExportJobMessage
from app.services.chatbot_export_service import sweep_expired_export_archives
from app.services.chatbot_service import ChatbotService
from app.services.library_service import LibraryService
from app.services.selection_service import SelectionService
from app.tests.supervised_factories import error_detail, make_chatbot, make_request

MOODLE_TOKEN = "moodle-secret-token"
SYNCED_AT = datetime(2026, 10, 23, 6, 2, 11, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


@pytest.fixture
def broker() -> Iterator[AsyncMock]:
    """A stand-in for the shared broker; its publish replaces the real one."""
    fake = AsyncMock()
    with patch.object(shared_broker, "publish", fake.publish):
        yield fake


def _link(
    db: Session, chatbot: Chatbot, datasource: DataSource, keys: list[str]
) -> None:
    db.add(
        KnowledgeBaseDatasourceLink(
            knowledge_base_id=chatbot.knowledge_base_id,
            datasource_id=datasource.id,
            selection=SelectionService.serialize_selections(keys),
        )
    )
    db.commit()


def _link_moodle(
    db: Session,
    chatbot: Chatbot,
    owner: User,
    courses: list[tuple[str, datetime | None, str | None]],
    missing_course_ids: list[str],
) -> None:
    """Link Moodle courses (id, content_last_sync, content_sync_error), and
    selections for courses with no MoodleCourse row."""
    datasource = DataSource(
        name="Moodle", source_type=SourceType.MOODLE, owner_id=owner.id
    )
    db.add(datasource)
    db.flush()
    config = MoodleDataSourceConfig(
        datasource_id=datasource.id,
        domain="https://moodle.example.org",
        token=MOODLE_TOKEN,
    )
    db.add(config)
    db.flush()
    for course_id, last_sync, error in courses:
        db.add(
            MoodleCourse(
                datasource_config_id=config.id,
                moodle_course_id=course_id,
                moodle_course_name=f"Course {course_id}",
                moodle_course_files="{}",
                content_last_sync=last_sync,
                content_sync_status=(
                    CourseSyncState.ERROR if error else CourseSyncState.CONTENT_SYNCED
                ),
                content_sync_error=error,
            )
        )
    db.commit()
    course_ids = [c[0] for c in courses] + missing_course_ids
    _link(db, chatbot, datasource, [f"course:{c}" for c in course_ids])


def _link_files(db: Session, chatbot: Chatbot, owner: User) -> UploadedFile:
    pool = LibraryService(db).get_or_create_file_pool(owner)
    uploaded = UploadedFile(
        datasource_id=pool.id,
        original_filename="syllabus.pdf",
        stored_filename="s.pdf",
        file_size=12,
        mime_type="application/pdf",
        file_hash="abc",
        storage_path="alice/users/u/library/s.pdf",
        status=FileStatus.UPLOADED,
    )
    pending = UploadedFile(
        datasource_id=pool.id,
        original_filename="half.pdf",
        stored_filename="h.pdf",
        file_size=12,
        mime_type="application/pdf",
        file_hash="def",
        status=FileStatus.UPLOADING,
    )
    db.add_all([uploaded, pending])
    db.commit()
    _link(db, chatbot, pool, [f"file:{uploaded.id}", f"file:{pending.id}"])
    return uploaded


async def _start(db: Session, chatbot: Chatbot, user: User) -> UUID:
    response: ExportStartedResponse = await start_chatbot_export(
        make_request("POST", {}, {}), chatbot.id, db, user
    )
    return response.job_id


def _detail(error: HTTPException) -> dict[str, Any]:
    assert isinstance(error.detail, dict)
    return error.detail


async def test_courses_without_a_cache_block_the_export(
    db: Session, test_user: User, broker: AsyncMock
) -> None:
    chatbot = make_chatbot(db, test_user)
    _link_moodle(
        db,
        chatbot,
        test_user,
        [
            ("41", SYNCED_AT, None),
            ("43", None, "MoodleAuthenticationError: invalid token"),
        ],
        ["51"],
    )

    with pytest.raises(HTTPException) as exc_info:
        await _start(db, chatbot, test_user)

    assert exc_info.value.status_code == 409
    assert _detail(exc_info.value) == {
        "code": "courses_never_synced",
        "courses": [
            {
                "course_id": "43",
                "course_name": "Course 43",
                "reason": "never_synced",
                "last_error": "MoodleAuthenticationError: invalid token",
                "auth_error": True,
            },
            {
                "course_id": "51",
                "course_name": None,
                "reason": "not_in_moodle",
                "last_error": None,
                "auth_error": False,
            },
        ],
    }
    broker.publish.assert_not_awaited()


async def test_course_whose_last_sync_failed_exports_its_older_cache(
    db: Session, test_user: User, broker: AsyncMock
) -> None:
    chatbot = make_chatbot(db, test_user)
    _link_moodle(
        db, chatbot, test_user, [("42", SYNCED_AT, "MoodleConnectionError: x")], []
    )
    uploaded = _link_files(db, chatbot, test_user)

    job_id = await _start(db, chatbot, test_user)

    broker.publish.assert_awaited_once()
    body = broker.publish.await_args.args[0]
    assert broker.publish.await_args.kwargs["routing_key"] == "export_jobs"
    assert MOODLE_TOKEN not in body
    message = ExportJobMessage.model_validate_json(body)
    assert message.job_id == job_id
    assert message.archive_key.endswith(f"/exports/{job_id}.zip")
    assert [c.course_id for c in message.moodle_courses] == ["42"]
    assert [f.storage_path for f in message.files] == [uploaded.storage_path]
    assert [s.reason for s in message.skipped_selections] == ["file_not_uploaded"]


@pytest.mark.usefixtures("broker")
async def test_second_export_is_refused_while_one_runs(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    first = await _start(db, chatbot, test_user)

    with pytest.raises(HTTPException) as exc_info:
        await _start(db, chatbot, test_user)

    assert exc_info.value.status_code == 409
    assert error_detail(exc_info.value) == {
        "code": "export_already_running",
        "job_id": str(first),
    }


@pytest.mark.usefixtures("broker")
async def test_only_the_owner_can_export(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    other = User(email="other@example.com", role="user")
    db.add(other)
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        await _start(db, chatbot, other)

    assert exc_info.value.status_code == 403


async def test_publish_failure_fails_the_job(
    db: Session, test_user: User, broker: AsyncMock
) -> None:
    chatbot = make_chatbot(db, test_user)
    broker.publish.side_effect = ConnectionError("broker down")

    with pytest.raises(HTTPException) as exc_info:
        await _start(db, chatbot, test_user)

    assert exc_info.value.status_code == 503
    detail = error_detail(exc_info.value)
    assert detail["code"] == "export_publish_failed"
    job = db.get(Job, UUID(detail["job_id"]))
    assert job is not None
    assert job.status == JobStatus.FAILED


@pytest.mark.usefixtures("broker")
async def test_export_job_stays_out_of_indexing(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    job_id = await _start(db, chatbot, test_user)
    chatbot.knowledge_base.status = KnowledgeBaseStatus.PROCESSING
    db.commit()

    status = get_chatbot_job_status(chatbot.id, db, test_user)
    await cancel_chatbot_indexing(chatbot.id, db, test_user, ChatbotService(db))

    assert status.status is None
    assert (
        JobRepository(db).get_active_for_knowledge_base(chatbot.knowledge_base_id)
        is None
    )
    job = db.get(Job, job_id)
    assert job is not None
    assert job.status == JobStatus.PENDING


@pytest.mark.usefixtures("broker")
async def test_latest_export_while_running(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    with pytest.raises(HTTPException) as exc_info:
        get_latest_chatbot_export(chatbot.id, db, test_user)
    assert exc_info.value.status_code == 404

    job_id = await _start(db, chatbot, test_user)
    latest = get_latest_chatbot_export(chatbot.id, db, test_user)

    assert latest.job_id == job_id
    assert latest.status == JobStatus.PENDING
    assert latest.size_bytes is None
    assert latest.over_import_cap is None
    assert latest.archive_available is False
    assert latest.expires_at is None


@pytest.mark.parametrize(
    ("size_bytes", "over_cap"),
    [(IMPORT_MAX_ARCHIVE_BYTES, False), (IMPORT_MAX_ARCHIVE_BYTES + 1, True)],
)
@pytest.mark.usefixtures("broker")
async def test_completed_export_is_downloadable(
    db: Session,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
    size_bytes: int,
    over_cap: bool,
) -> None:
    monkeypatch.setattr(StorageManager, "file_exists", MagicMock(return_value=True))
    chatbot = make_chatbot(db, test_user)
    job_id = await _start(db, chatbot, test_user)

    await export_job_complete(
        {"job_id": str(job_id), "size_bytes": size_bytes, "entry_count": 12}, db
    )
    latest = get_latest_chatbot_export(chatbot.id, db, test_user)
    response = download_chatbot_export(chatbot.id, job_id, db, test_user)
    job = db.get(Job, job_id)
    assert job is not None and job.completed_at is not None

    assert latest.status == JobStatus.COMPLETED
    assert latest.size_bytes == size_bytes
    assert latest.over_import_cap is over_cap
    assert latest.archive_available is True
    assert latest.expires_at == job.completed_at + timedelta(
        hours=settings.EXPORT_RETENTION_HOURS
    )
    assert response.media_type == "application/zip"
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="Histoire-'
    )
    assert response.headers["content-length"] == str(size_bytes)


@pytest.mark.usefixtures("broker")
async def test_download_refusals(
    db: Session,
    test_user: User,
) -> None:
    chatbot = make_chatbot(db, test_user)
    job_id = await _start(db, chatbot, test_user)

    with pytest.raises(HTTPException) as not_ready:
        download_chatbot_export(chatbot.id, job_id, db, test_user)
    with pytest.raises(HTTPException) as foreign:
        download_chatbot_export(chatbot.id, uuid4(), db, test_user)

    await export_job_complete(
        {"job_id": str(job_id), "size_bytes": 10, "entry_count": 3}, db
    )
    job = db.get(Job, job_id)
    assert job is not None
    job.completed_at = datetime(2026, 1, 1, tzinfo=UTC)
    db.commit()
    storage = MagicMock()
    storage.delete_file.return_value = True
    sweep_expired_export_archives(db, storage, datetime.now(UTC))
    with pytest.raises(HTTPException) as deleted:
        download_chatbot_export(chatbot.id, job_id, db, test_user)

    assert not_ready.value.status_code == 409
    assert error_detail(not_ready.value)["code"] == "export_not_ready"
    assert foreign.value.status_code == 404
    assert deleted.value.status_code == 410
    assert error_detail(deleted.value)["code"] == "archive_deleted"
    after_sweep = get_latest_chatbot_export(chatbot.id, db, test_user)
    assert after_sweep.archive_available is False
    assert after_sweep.expires_at is None


@pytest.mark.usefixtures("broker")
async def test_failed_export_reports_its_code(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    job_id = await _start(db, chatbot, test_user)

    await export_job_failed(
        {
            "job_id": str(job_id),
            "error_code": "missing_course_cache",
            "error": "ExportCourseError: no manifest",
            "course_name": "Biology",
        },
        db,
    )
    latest = get_latest_chatbot_export(chatbot.id, db, test_user)

    assert latest.status == JobStatus.FAILED
    assert latest.error_code == "missing_course_cache"
    assert latest.error_message == "ExportCourseError: no manifest"
    assert latest.archive_available is False
    job = db.get(Job, job_id)
    assert job is not None
    assert json.loads(job.result_summary or "{}")["course_name"] == "Biology"
