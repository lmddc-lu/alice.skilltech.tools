"""Tests for the orphan job-file cleanup script.

build_plan is read-only; apply_plan deletes the planned rows. Library
items (datasources, uploaded files) must never be planned: existing
without a knowledge-base link or selection is their normal state.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from app.models.enums import JobFileState, SourceType
from app.models.tables import DataSource, JobFile, UploadedFile, User
from app.services.orphan_detection import find_orphan_job_files
from scripts.cleanup_orphans import apply_plan, build_plan

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _datasource(db: Session, user: User) -> DataSource:
    ds = DataSource(name="ds", source_type=SourceType.FILE.value, owner_id=user.id)
    db.add(ds)
    db.commit()
    db.refresh(ds)
    return ds


def _uploaded_file(db: Session, ds: DataSource, name: str = "x.pdf") -> UploadedFile:
    uf = UploadedFile(
        datasource_id=ds.id,
        original_filename=name,
        stored_filename=name,
        file_size=100,
        mime_type="application/pdf",
        file_hash="h",
        storage_path=f"alice/users/{ds.owner_id}/library/{name}",
    )
    db.add(uf)
    db.commit()
    db.refresh(uf)
    return uf


def _job_file(db: Session, external_file_id: str) -> JobFile:
    jf = JobFile(
        job_id=uuid.uuid4(),
        external_file_id=external_file_id,
        filename="x.pdf",
        state=JobFileState.INGESTED.value,
    )
    db.add(jf)
    db.commit()
    db.refresh(jf)
    return jf


# ---------------------------------------------------------------------------
# build_plan (read-only)
# ---------------------------------------------------------------------------


def test_build_plan_is_read_only(db: Session) -> None:
    dangling = _job_file(db, str(uuid.uuid4()))

    plan = build_plan(db)

    # nothing deleted by planning
    assert db.get(JobFile, dangling.id) is not None
    assert str(dangling.id) in plan.orphan_job_file_ids


def test_unlinked_library_items_are_not_planned(db: Session, test_user: User) -> None:
    """Library files and datasources without links are normal, never orphans."""
    ds = _datasource(db, test_user)
    uf = _uploaded_file(db, ds)
    referencing = _job_file(db, str(uf.id))

    plan = build_plan(db)

    assert plan.orphan_job_file_ids == []
    assert db.get(UploadedFile, uf.id) is not None
    assert db.get(JobFile, referencing.id) is not None


def test_non_uuid_job_files_are_skipped(db: Session) -> None:
    """Moodle/NextCloud native ids must never be planned for deletion."""
    _job_file(db, "19983")  # moodle-style numeric id

    plan = build_plan(db)

    assert plan.orphan_job_file_ids == []


# ---------------------------------------------------------------------------
# apply_plan
# ---------------------------------------------------------------------------


def test_apply_deletes_dangling_job_files_only(db: Session, test_user: User) -> None:
    ds = _datasource(db, test_user)
    keep = _uploaded_file(db, ds, "keep.pdf")

    dangling = _job_file(db, str(uuid.uuid4()))
    healthy = _job_file(db, str(keep.id))

    plan = build_plan(db)
    apply_plan(db, plan)

    assert db.get(JobFile, dangling.id) is None
    assert db.get(JobFile, healthy.id) is not None
    assert db.get(UploadedFile, keep.id) is not None
    assert db.get(DataSource, ds.id) is not None
    assert plan.applied is True
    assert find_orphan_job_files(db).count == 0
