"""Detect orphaned data left behind by partial-failure paths.

Read-only: identifies orphans but never deletes. Callers decide what to
do with the report.

Datasources and uploaded files are user-library items: existing without
a knowledge-base link or selection is their normal state, so they are
never reported as orphans.

Categories:
- DB: knowledge bases, jobs, and job files with no valid parent
  reference. Usually from a swallowed exception in `delete_chatbot`.
- S3: objects in the bucket not referenced by any DB row. Usually from
  a failed S3 delete when removing a library file or datasource.

Vector store (Qdrant via Hayhooks) orphans are out of scope. Hayhooks
has no list-collections endpoint today.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlmodel import Session, select

from app.core.config import settings
from app.models.enums import JobStatus, JobType
from app.models.tables import (
    Chatbot,
    DataSource,
    Job,
    JobFile,
    KnowledgeBase,
    UploadedFile,
)
from app.services.chatbot_export_service import export_summary

if TYPE_CHECKING:
    from app.core.storage import StorageManager

logger = logging.getLogger(__name__)

# cap on ids/paths kept per report so output stays printable for very
# large leaks. count is still the true total.
_SAMPLE_LIMIT = 100


@dataclass
class OrphanReport:
    """A single category's findings.

    count is the true total. sample_ids is capped at _SAMPLE_LIMIT.
    """

    category: str
    description: str
    count: int = 0
    sample_ids: list[str] = field(default_factory=list)

    def add(self, identifier: str) -> None:
        self.count += 1
        if len(self.sample_ids) < _SAMPLE_LIMIT:
            self.sample_ids.append(identifier)

    def is_empty(self) -> bool:
        return self.count == 0


# ---------------------------------------------------------------------------
# DB-only detectors
# ---------------------------------------------------------------------------


def find_orphan_knowledge_bases(session: Session) -> OrphanReport:
    """KnowledgeBase rows with no Chatbot referencing them.

    Most common cause: delete_chatbot removes the chatbot row first; if
    KB cleanup later raises, the KB stays around forever.
    """
    report = OrphanReport(
        category="db.orphan_knowledge_bases",
        description="KnowledgeBase rows not referenced by any Chatbot",
    )
    referenced_kb_ids: set[uuid.UUID] = set(
        session.exec(select(Chatbot.knowledge_base_id)).all()
    )
    for kb in session.exec(select(KnowledgeBase)).all():
        if kb.id not in referenced_kb_ids:
            report.add(str(kb.id))
    return report


def find_stuck_jobs(session: Session) -> OrphanReport:
    """Jobs in PENDING/RUNNING whose KB no longer exists.

    Caused by a chatbot/KB delete during an in-flight indexing job. The
    KB row is gone, worker progress updates have nowhere to land, and
    the job stays "active" forever to the cancel/scheduler paths.
    """
    report = OrphanReport(
        category="db.stuck_jobs_missing_kb",
        description=(
            "Jobs in PENDING or RUNNING status whose knowledge_base_id no longer exists"
        ),
    )
    kb_ids: set[uuid.UUID] = set(session.exec(select(KnowledgeBase.id)).all())
    active_statuses = (JobStatus.PENDING.value, JobStatus.RUNNING.value)
    stmt = select(Job).where(
        Job.status.in_(active_statuses),  # type: ignore[attr-defined]
        Job.knowledge_base_id.is_not(None),  # type: ignore[union-attr]
    )
    for job in session.exec(stmt).all():
        if job.knowledge_base_id not in kb_ids:
            report.add(str(job.id))
    return report


def find_orphan_job_files(session: Session) -> OrphanReport:
    """JobFile rows whose UUID external_file_id is not a real UploadedFile id.

    JobFile.external_file_id is a generic string: for FILE-datasource
    ingestion it holds the UploadedFile UUID, for Moodle/NextCloud it
    holds the source-system's native id (e.g. "19983"). Only UUID-shaped
    ids can be reconciled here. Non-UUIDs are skipped to avoid swamping
    the report with Moodle job files that are working as intended.
    """
    report = OrphanReport(
        category="db.orphan_job_files",
        description=(
            "JobFile rows whose UUID external_file_id does not match any "
            "UploadedFile.id. Non-UUID ids are skipped because those belong "
            "to Moodle/NextCloud syncs, not local uploads"
        ),
    )
    uploaded_ids: set[str] = {
        str(uid) for uid in session.exec(select(UploadedFile.id)).all()
    }
    for jf in session.exec(select(JobFile)).all():
        try:
            uuid.UUID(jf.external_file_id)
        except (ValueError, AttributeError):
            continue
        if jf.external_file_id not in uploaded_ids:
            report.add(str(jf.id))
    return report


# ---------------------------------------------------------------------------
# S3 detectors
# ---------------------------------------------------------------------------


def _live_export_job_ids(session: Session) -> set[str]:
    """Ids of export jobs whose archive the retention sweep has not deleted."""
    jobs = session.exec(select(Job).where(Job.job_type == JobType.EXPORT.value))
    return {
        str(job.id) for job in jobs if export_summary(job).archive_deleted_at is None
    }


def _iter_known_s3_paths(
    session: Session,
) -> tuple[set[str], set[str], set[str], set[str]]:
    """Build the set of S3 paths the DB expects to exist.

    Returns (file_paths, asset_paths, datasource_ids, export_job_ids).
    asset_paths holds chatbot avatars and header logos; datasource_ids is
    used to recognise which connections/<id>/ prefixes are live, and
    export_job_ids which exports/<job_id>.zip archives are.
    """
    file_paths: set[str] = {
        sp for sp in session.exec(select(UploadedFile.storage_path)).all() if sp
    }
    asset_paths: set[str] = {
        ap for ap in session.exec(select(Chatbot.avatar_storage_path)).all() if ap
    } | {
        lp for lp in session.exec(select(Chatbot.header_logo_storage_path)).all() if lp
    }
    datasource_ids: set[str] = {
        str(ds_id) for ds_id in session.exec(select(DataSource.id)).all()
    }
    return file_paths, asset_paths, datasource_ids, _live_export_job_ids(session)


def _classify_s3_object(
    object_name: str,
    file_paths: set[str],
    asset_paths: set[str],
    datasource_ids: set[str],
    export_job_ids: set[str],
) -> str | None:
    """Return the orphan category for object_name or None if known.

    Path layout (see app.core.storage):
    - {namespace}/users/{user_id}/library/{file_id}{ext}: library files,
      tracked in UploadedFile.storage_path
    - {namespace}/users/{user_id}/connections/{ds_id}/...: Moodle /
      NextCloud sync caches, not in UploadedFile
    - {namespace}/users/{user_id}/chatbots/{chatbot_id}/avatar/... and
      .../header-logo/...: chatbot assets, tracked in Chatbot columns
    - {namespace}/users/{user_id}/exports/{job_id}.zip: chatbot archives,
      known while their export job exists and the retention sweep has not
      deleted them

    For sync-cache objects under a live connection we only verify the
    datasource itself still exists (Moodle file ids are external numeric
    ids stored only in the source system).
    """
    # tracked storage paths win over directory heuristics
    if object_name in file_paths:
        return None

    parts = object_name.split("/")
    # need at least: namespace / users / user_id / section / filename
    if len(parts) < 5 or parts[0] != settings.APP_S3_NAMESPACE or parts[1] != "users":
        return "s3.unknown_path"

    section = parts[3]
    if section == "library":
        # library/ is tracked per-file in DB and file_paths already
        # cleared the known ones
        return "s3.orphan_uploaded_file"
    if section == "connections":
        ds_id = parts[4]
        if ds_id not in datasource_ids:
            return "s3.orphan_datasource_dir"
        # Moodle/NextCloud sync cache; existence managed externally
        return None
    if section == "chatbots":
        # avatar/header-logo columns already pin the live ones
        if object_name in asset_paths:
            return None
        return "s3.orphan_avatar"
    if section == "exports":
        job_id = parts[4].removesuffix(".zip")
        if len(parts) == 5 and parts[4].endswith(".zip") and job_id in export_job_ids:
            return None
        return "s3.orphan_export_archive"
    return "s3.unknown_path"


def find_s3_orphans(
    session: Session, storage: StorageManager
) -> dict[str, OrphanReport]:
    """Walk the bucket once and classify each object against DB references.

    Returns five reports keyed by category name.
    """
    file_paths, asset_paths, datasource_ids, export_job_ids = _iter_known_s3_paths(
        session
    )

    reports: dict[str, OrphanReport] = {
        "s3.orphan_datasource_dir": OrphanReport(
            category="s3.orphan_datasource_dir",
            description=(
                "S3 objects under connections/{id}/ where {id} is not a live DataSource"
            ),
        ),
        "s3.orphan_uploaded_file": OrphanReport(
            category="s3.orphan_uploaded_file",
            description=(
                "S3 objects under library/ not referenced by "
                "any UploadedFile.storage_path"
            ),
        ),
        "s3.orphan_avatar": OrphanReport(
            category="s3.orphan_avatar",
            description=(
                "Chatbot asset objects not referenced by any Chatbot "
                "avatar/header-logo column"
            ),
        ),
        "s3.orphan_export_archive": OrphanReport(
            category="s3.orphan_export_archive",
            description=(
                "Objects under exports/ with no export job, or whose job "
                "records the archive as deleted"
            ),
        ),
        "s3.unknown_path": OrphanReport(
            category="s3.unknown_path",
            description=(
                "S3 objects whose path doesn't match the "
                "{namespace}/users/ layout. Surface for manual review."
            ),
        ),
    }

    # empty prefix = whole bucket
    for object_name in storage.list_files(prefix="", recursive=True):
        category = _classify_s3_object(
            object_name, file_paths, asset_paths, datasource_ids, export_job_ids
        )
        if category is None:
            continue
        reports[category].add(object_name)
    return reports


# ---------------------------------------------------------------------------
# Top-level entry
# ---------------------------------------------------------------------------


def detect_all(
    session: Session, storage: StorageManager | None = None
) -> list[OrphanReport]:
    """Run every detector and return a flat list of reports.

    Pass storage=None to skip S3 detection; DB-only checks still run.
    """
    reports: list[OrphanReport] = [
        find_orphan_knowledge_bases(session),
        find_stuck_jobs(session),
        find_orphan_job_files(session),
    ]
    if storage is not None:
        try:
            reports.extend(find_s3_orphans(session, storage).values())
        except Exception as exc:
            logger.error("S3 orphan detection failed: %s", exc)
    return reports
