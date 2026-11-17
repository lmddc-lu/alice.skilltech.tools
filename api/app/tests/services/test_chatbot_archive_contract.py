"""Pin what the API and the worker share for chatbot archives and course status.

The API and the worker have no shared library, so chatbot_archive_format.py
is vendored verbatim into both, and the worker mirrors CourseSyncOutcome in
its adapter contract. The golden fixture the worker builds from must be a
message the API can send, and the manifest it gives one the API can read.
CI fails as soon as either side drifts.
"""

from pathlib import Path

from app.models.enums import CourseSyncOutcome, ExportErrorCode
from app.services.chatbot_archive_format import ExportError
from app.services.chatbot_archive_models import ArchiveManifest, ExportJobMessage
from app.tests.repositories.test_jobfilestate_contract import (
    extract_worker_constants,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
API_COPY = REPO_ROOT / "api" / "app" / "services" / "chatbot_archive_format.py"
WORKER_COPY = (
    REPO_ROOT / "sync" / "worker" / "src" / "core" / "chatbot_archive_format.py"
)
FIXTURE_DIR = REPO_ROOT / "api" / "app" / "tests" / "fixtures" / "chatbot_archive_v2"
WORKER_SOURCE_ADAPTER = (
    REPO_ROOT / "sync" / "worker" / "src" / "core" / "source_adapter.py"
)


def test_api_and_worker_archive_formats_match() -> None:
    assert API_COPY.read_text() == WORKER_COPY.read_text(), (
        f"{API_COPY} and {WORKER_COPY} have drifted. "
        "Re-vendor by copying one over the other; the two must stay byte-identical."
    )


def test_worker_course_sync_outcome_matches_api_enum() -> None:
    worker_outcomes = extract_worker_constants(
        WORKER_SOURCE_ADAPTER, "CourseSyncOutcome"
    )
    api_outcomes = {member.name: member.value for member in CourseSyncOutcome}

    assert worker_outcomes == api_outcomes, (
        "CourseSyncOutcome drift between worker and API. "
        f"Worker: {worker_outcomes}\nAPI: {api_outcomes}"
    )


def test_archive_export_errors_match_api_enum() -> None:
    assert {member.value for member in ExportError} == {
        member.value for member in ExportErrorCode
    }


def test_golden_fixture_message_is_a_valid_export_message() -> None:
    ExportJobMessage.model_validate_json(
        (FIXTURE_DIR / "export_message.json").read_text()
    )


def test_golden_fixture_manifest_is_readable() -> None:
    manifest = ArchiveManifest.model_validate_json(
        (FIXTURE_DIR / "expected_manifest.json").read_text()
    )

    assert [c.course_name for c in manifest.moodle_courses] == [
        "Biology 2027",
        "Chemistry",
    ]
