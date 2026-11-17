"""Source adapter base class.

A SourceAdapter is the strategy for one SourceType. The worker keeps a
{SourceType: SourceAdapter} registry and dispatches each pipeline through it.

sync_metadata / sync_content raise on unsupported types so misconfigured
datasources fail loudly. ensure_content and collect_files default to no-ops
for types with no work in those phases.

sync_content and ensure_content also return one CourseResult per selected
Moodle course (an empty list for other types). When a course fails, they
still try the others, then re-raise the first failure with every result
attached (attach_course_results), so the job fails exactly as before.
"""

from __future__ import annotations

from typing import TypedDict

from core.source_types import SourceType

_COURSE_RESULTS_ATTR = "course_results"


class PrunedFile(TypedDict):
    """A stale object removed from storage; its index documents must go too.

    The index delete matches on file_id when known, on basename otherwise.
    """

    file_id: str | None
    basename: str


class CourseSyncOutcome:
    """Result of one Moodle course in a content sync or ingestion.

    Mirrors app.models.enums.CourseSyncOutcome. Pinned by
    test_chatbot_archive_contract.py.
    """

    # the course cache was (re)built from the Moodle export
    DOWNLOADED = "downloaded"
    # the cache already matched the export
    UNCHANGED = "unchanged"
    FAILED = "failed"
    # the course is no longer in the Moodle export
    ABSENT = "absent"


class CourseResult(TypedDict):
    """One entry of ``course_results`` in the content sync and ingestion
    outcome messages. ``error`` is set only for a failed course."""

    datasource_id: str
    course_id: str
    outcome: str
    error: str | None


def course_error_text(error: BaseException) -> str:
    """The ``error`` of a failed CourseResult."""
    return f"{type(error).__name__}: {error}"


def attach_course_results(error: BaseException, results: list[CourseResult]) -> None:
    """Carry the course results of a failed run on the exception it raises."""
    setattr(error, _COURSE_RESULTS_ATTR, results)


def attached_course_results(error: BaseException) -> list[CourseResult] | None:
    """The course results attached to an exception, or None when the
    failure happened before any course was tried."""
    results: list[CourseResult] | None = getattr(error, _COURSE_RESULTS_ATTR, None)
    return results


class SourceAdapter:
    """Strategy contract for one source type. Subclasses set `source_type`."""

    source_type: SourceType

    def sync_metadata(self, message: dict, force: bool) -> list[dict]:
        raise ValueError(
            f"Metadata sync not supported for source_type {self.source_type.name}"
        )

    def sync_content(
        self, message: dict, selected_files: list, force: bool
    ) -> tuple[int, list[CourseResult]]:
        """Returns (files_downloaded, course_results)."""
        raise ValueError(
            f"Content sync not supported for source_type {self.source_type.name}"
        )

    def ensure_content(
        self,
        datasource: dict,
        owner_id: str,
        selected_files: list,
        force: bool,
    ) -> tuple[int, list[PrunedFile], list[CourseResult]]:
        """Returns (files_downloaded, pruned, course_results)."""
        return 0, [], []

    def collect_files(self, datasource: dict, owner_id: str) -> list[dict]:
        return []
