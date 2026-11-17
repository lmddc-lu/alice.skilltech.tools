"""Tests for orphan detection.

DB detectors run against the in-memory SQLite from conftest. The S3
classifier is unit-tested without touching MinIO.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from app.core.config import settings
from app.models.enums import (
    ChatbotPersonaType,
    JobFileState,
    JobStatus,
    JobType,
)
from app.models.tables import (
    Chatbot,
    Job,
    JobFile,
    KnowledgeBase,
    User,
)
from app.services.orphan_detection import (
    _classify_s3_object,
    _live_export_job_ids,
    detect_all,
    find_orphan_job_files,
    find_orphan_knowledge_bases,
    find_stuck_jobs,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_kb(db: Session, user: User, name: str = "kb") -> KnowledgeBase:
    kb = KnowledgeBase(name=name, user_id=user.id)
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return kb


def _make_chatbot(db: Session, user: User, kb: KnowledgeBase) -> Chatbot:
    chatbot = Chatbot(
        name="cb",
        owner_id=user.id,
        knowledge_base_id=kb.id,
        persona_type=ChatbotPersonaType.TEACHER.value,
    )
    db.add(chatbot)
    db.commit()
    db.refresh(chatbot)
    return chatbot


# ---------------------------------------------------------------------------
# DB detector tests
# ---------------------------------------------------------------------------


def test_empty_db_has_no_orphans(db: Session) -> None:
    reports = detect_all(db, storage=None)
    assert all(r.is_empty() for r in reports), [r for r in reports if not r.is_empty()]


def test_kb_with_chatbot_is_not_orphan(db: Session, test_user: User) -> None:
    kb = _make_kb(db, test_user)
    _make_chatbot(db, test_user, kb)
    assert find_orphan_knowledge_bases(db).is_empty()


def test_kb_without_chatbot_is_orphan(db: Session, test_user: User) -> None:
    kb = _make_kb(db, test_user, name="dangling")
    report = find_orphan_knowledge_bases(db)
    assert report.count == 1
    assert str(kb.id) in report.sample_ids


def test_stuck_pending_job_with_missing_kb(db: Session, test_user: User) -> None:
    missing_kb_id = uuid.uuid4()
    job = Job(
        job_type=JobType.INGESTION.value,
        status=JobStatus.PENDING.value,
        user_id=test_user.id,
        knowledge_base_id=missing_kb_id,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    report = find_stuck_jobs(db)
    assert report.count == 1
    assert str(job.id) in report.sample_ids


def test_completed_job_is_not_stuck(db: Session, test_user: User) -> None:
    """Only PENDING/RUNNING count as stuck; finalised states are fine."""
    job = Job(
        job_type=JobType.INGESTION.value,
        status=JobStatus.COMPLETED.value,
        user_id=test_user.id,
        knowledge_base_id=uuid.uuid4(),
    )
    db.add(job)
    db.commit()
    assert find_stuck_jobs(db).is_empty()


def test_orphan_job_file(db: Session, test_user: User) -> None:
    job = Job(
        job_type=JobType.INGESTION.value,
        status=JobStatus.COMPLETED.value,
        user_id=test_user.id,
        knowledge_base_id=uuid.uuid4(),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    jf = JobFile(
        job_id=job.id,
        external_file_id=str(uuid.uuid4()),  # references nothing
        filename="ghost.pdf",
        state=JobFileState.PENDING.value,
    )
    db.add(jf)
    db.commit()

    report = find_orphan_job_files(db)
    assert report.count == 1
    assert str(jf.id) in report.sample_ids


def test_moodle_jobfile_external_id_is_not_orphan(db: Session, test_user: User) -> None:
    """Moodle ingestion stores source-system ids (e.g. "19983") in
    external_file_id. Non-UUIDs are skipped to avoid false positives."""
    job = Job(
        job_type=JobType.INGESTION.value,
        status=JobStatus.COMPLETED.value,
        user_id=test_user.id,
        knowledge_base_id=uuid.uuid4(),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    jf = JobFile(
        job_id=job.id,
        external_file_id="19983",  # Moodle id, not a UUID
        filename="quiz.h5p",
        state=JobFileState.PENDING.value,
    )
    db.add(jf)
    db.commit()

    assert find_orphan_job_files(db).is_empty()


# ---------------------------------------------------------------------------
# S3 classifier tests (no MinIO required)
# ---------------------------------------------------------------------------


def _user_base() -> str:
    return f"{settings.APP_S3_NAMESPACE}/users/{uuid.uuid4()}"


def test_classifier_recognises_known_library_file() -> None:
    path = f"{_user_base()}/library/{uuid.uuid4()}.pdf"
    assert (
        _classify_s3_object(
            path,
            file_paths={path},
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        is None
    )


def test_classifier_flags_untracked_library_file() -> None:
    path = f"{_user_base()}/library/leaked.pdf"
    assert (
        _classify_s3_object(
            path,
            file_paths=set(),
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        == "s3.orphan_uploaded_file"
    )


def test_classifier_accepts_sync_cache_under_live_connection() -> None:
    """Moodle sync caches under connections/{id}/, not tracked in
    UploadedFile so we only verify the datasource is alive."""
    ds_id = str(uuid.uuid4())
    path = (
        f"{_user_base()}/connections/{ds_id}/moodle/"
        "https_x.eu/course_11/section_1/activity_296/file_19983_x.docx"
    )
    assert (
        _classify_s3_object(
            path,
            file_paths=set(),
            asset_paths=set(),
            datasource_ids={ds_id},
            export_job_ids=set(),
        )
        is None
    )


def test_classifier_flags_sync_cache_under_dead_connection() -> None:
    """Dead datasource means the whole prefix is orphaned."""
    path = (
        f"{_user_base()}/connections/00000000-0000-0000-0000-000000000000/"
        "moodle/https_x.eu/course_1/file_1.pdf"
    )
    assert (
        _classify_s3_object(
            path,
            file_paths=set(),
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        == "s3.orphan_datasource_dir"
    )


def test_classifier_recognises_tracked_file_on_legacy_path() -> None:
    """A tracked storage_path is never an orphan, whatever its layout:
    what UploadedFile records is what file_streaming serves."""
    path = "u@e.com/ns/datasources/00000000-0000-0000-0000-000000000000/uploads/x.pdf"
    assert (
        _classify_s3_object(
            path,
            file_paths={path},
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        is None
    )


def test_classifier_flags_orphan_avatar() -> None:
    path = f"{_user_base()}/chatbots/{uuid.uuid4()}/avatar/old.png"
    assert (
        _classify_s3_object(
            path,
            file_paths=set(),
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        == "s3.orphan_avatar"
    )


def test_classifier_recognises_known_avatar() -> None:
    path = f"{_user_base()}/chatbots/{uuid.uuid4()}/avatar/current.png"
    assert (
        _classify_s3_object(
            path,
            file_paths=set(),
            asset_paths={path},
            datasource_ids=set(),
            export_job_ids=set(),
        )
        is None
    )


def test_classifier_recognises_known_header_logo() -> None:
    path = f"{_user_base()}/chatbots/{uuid.uuid4()}/header-logo/current.svg"
    assert (
        _classify_s3_object(
            path,
            file_paths=set(),
            asset_paths={path},
            datasource_ids=set(),
            export_job_ids=set(),
        )
        is None
    )


def test_classifier_flags_unknown_section() -> None:
    assert (
        _classify_s3_object(
            f"{_user_base()}/wat/something/else.bin",
            file_paths=set(),
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        == "s3.unknown_path"
    )


def test_classifier_flags_legacy_layout() -> None:
    """Untracked old-layout leftovers surface for manual review."""
    assert (
        _classify_s3_object(
            "u@e.com/alice/datasources/00000000-0000-0000-0000-000000000000/"
            "uploads/x.pdf",
            file_paths=set(),
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        == "s3.unknown_path"
    )


def test_classifier_flags_short_path() -> None:
    assert (
        _classify_s3_object(
            "too/short",
            file_paths=set(),
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=set(),
        )
        == "s3.unknown_path"
    )


# ---------------------------------------------------------------------------
# Top-level
# ---------------------------------------------------------------------------


def test_detect_all_skips_s3_when_storage_is_none(db: Session, test_user: User) -> None:
    _make_kb(db, test_user, name="dangling")
    reports = detect_all(db, storage=None)
    categories = {r.category for r in reports if not r.is_empty()}
    assert "db.orphan_knowledge_bases" in categories
    # no S3 reports at all
    assert not any(r.category.startswith("s3.") for r in reports)


def test_detect_all_continues_when_s3_listing_raises(
    db: Session, test_user: User
) -> None:
    """If bucket listing fails, DB report still comes back."""
    _make_kb(db, test_user, name="dangling")

    class _BoomStorage:
        def list_files(
            self, prefix: str, recursive: bool = True
        ) -> list[str]:  # pragma: no cover - argument signature only
            raise RuntimeError("minio down")

    reports = detect_all(db, storage=_BoomStorage())  # type: ignore[arg-type]
    categories = {r.category for r in reports if not r.is_empty()}
    assert "db.orphan_knowledge_bases" in categories


def _export_job(db: Session, user: User, result_summary: str | None) -> Job:
    job = Job(
        job_type=JobType.EXPORT.value,
        status=JobStatus.COMPLETED.value,
        user_id=user.id,
        input_params="{}",
        result_summary=result_summary,
    )
    db.add(job)
    db.commit()
    return job


def test_export_archive_with_a_live_job_is_known(db: Session, test_user: User) -> None:
    live = _export_job(db, test_user, '{"size_bytes": 10}')
    swept = _export_job(db, test_user, '{"archive_deleted_at": "2026-10-31T14:00:00Z"}')
    live_ids = _live_export_job_ids(db)

    def classify(job_id: uuid.UUID) -> str | None:
        return _classify_s3_object(
            f"{_user_base()}/exports/{job_id}.zip",
            file_paths=set(),
            asset_paths=set(),
            datasource_ids=set(),
            export_job_ids=live_ids,
        )

    assert classify(live.id) is None
    assert classify(swept.id) == "s3.orphan_export_archive"
    assert classify(uuid.uuid4()) == "s3.orphan_export_archive"
