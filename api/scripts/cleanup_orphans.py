"""Delete orphaned job-file rows.

Datasources and uploaded files are user-library items and are never
cleaned up here: existing without a knowledge-base link or selection is
their normal state. Deletion is user-driven via the library endpoints.

DRY-RUN BY DEFAULT. Nothing is deleted unless ``--apply`` is passed.

Usage (from api/):
    uv run python -m scripts.cleanup_orphans              # dry-run report
    uv run python -m scripts.cleanup_orphans --apply      # actually delete
"""

from __future__ import annotations

import argparse
import uuid
from dataclasses import dataclass, field

from sqlmodel import Session, select

from app.core.db import engine
from app.models.tables import JobFile, UploadedFile


@dataclass
class CleanupPlan:
    """What the run will delete, and what it actually deleted on --apply."""

    orphan_job_file_ids: list[str] = field(default_factory=list)
    applied: bool = False


def _is_uuid(value: str | None) -> bool:
    try:
        uuid.UUID(value)  # type: ignore[arg-type]
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def build_plan(session: Session) -> CleanupPlan:
    """Compute every row the cleanup would remove. Read-only."""
    plan = CleanupPlan()

    uploaded_id_strs: set[str] = {
        str(uf_id) for uf_id in session.exec(select(UploadedFile.id)).all()
    }

    # a UUID external_file_id that matches no UploadedFile row: the upload
    # was deleted after the job ran. Non-UUID ids belong to Moodle/NextCloud
    # syncs and are working as intended.
    for jf in session.exec(select(JobFile)).all():
        if not _is_uuid(jf.external_file_id):
            continue
        if jf.external_file_id not in uploaded_id_strs:
            plan.orphan_job_file_ids.append(str(jf.id))

    return plan


def apply_plan(session: Session, plan: CleanupPlan) -> None:
    """Execute the plan in one transaction."""
    for jf_id in plan.orphan_job_file_ids:
        jf = session.get(JobFile, uuid.UUID(jf_id))
        if jf is not None:
            session.delete(jf)

    session.commit()
    plan.applied = True


def _print_report(plan: CleanupPlan, *, applied: bool) -> None:
    verb = "Deleted" if applied else "Would delete"
    print(f"\nOrphan cleanup ({'APPLY' if applied else 'DRY-RUN'})\n")
    print(f"  {verb} {len(plan.orphan_job_file_ids)} dangling job file row(s)")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Delete orphaned job-file rows (dry-run unless --apply)."
    )
    parser.add_argument(
        "--apply", action="store_true", help="Actually delete (default: dry-run)"
    )
    args = parser.parse_args()

    with Session(engine) as session:
        plan = build_plan(session)
        if args.apply:
            apply_plan(session, plan)

    _print_report(plan, applied=args.apply)
    if not args.apply:
        print("Dry-run only. Re-run with --apply to delete.\n")


if __name__ == "__main__":
    main()
