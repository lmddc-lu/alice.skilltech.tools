"""Pins the worker's JobFileState/JobFileErrorCode constants and supported
file extensions to their API counterparts.

The worker in ``sync/worker/`` can't import from the API package, so it
ships its own copies of ``JobFileState`` and ``JobFileErrorCode`` that
have to stay in sync with ``app.models``. Parses ``worker.py`` with
``ast`` (no imports run) and asserts the definitions match. Adding a new
state or code? Update both sides.
"""

from __future__ import annotations

import ast
from pathlib import Path

from app.models.enums import JobFileErrorCode, JobFileState
from app.services.file_upload_service import LIBRARY_SUPPORTED_EXTENSIONS

WORKER_PATH = (
    Path(__file__).resolve().parents[4] / "sync" / "worker" / "src" / "worker.py"
)


def extract_worker_constants(source_path: Path, class_name: str) -> dict[str, str]:
    """Return {name: value} from a constants class in a worker source file."""
    tree = ast.parse(source_path.read_text())
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            constants: dict[str, str] = {}
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    constants[stmt.targets[0].id] = stmt.value.value
            return constants
    raise AssertionError(f"{class_name} class not found in {source_path}")


def test_worker_jobfilestate_matches_api_enum() -> None:
    worker_states = extract_worker_constants(WORKER_PATH, "JobFileState")
    api_states = {member.name: member.value for member in JobFileState}

    assert worker_states == api_states, (
        "JobFileState drift between worker and API. "
        f"Worker: {worker_states}\nAPI: {api_states}"
    )


def test_worker_jobfileerrorcode_matches_api_enum() -> None:
    worker_codes = extract_worker_constants(WORKER_PATH, "JobFileErrorCode")
    api_codes = {member.name: member.value for member in JobFileErrorCode}

    assert worker_codes == api_codes, (
        "JobFileErrorCode drift between worker and API. "
        f"Worker: {worker_codes}\nAPI: {api_codes}"
    )


WORKER_FILE_FORMATS_PATH = WORKER_PATH.parent / "core" / "file_formats.py"


def extract_worker_frozenset(source_path: Path, name: str) -> frozenset[str]:
    """Return the string members of a module-level ``name = frozenset({...})``."""
    tree = ast.parse(source_path.read_text())
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == name
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.args[0], ast.Set)
        ):
            return frozenset(
                element.value
                for element in node.value.args[0].elts
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            )
    raise AssertionError(f"{name} = frozenset({{...}}) not found in {source_path}")


def test_worker_supported_extensions_match_library_upload_check() -> None:
    """The worker fails Moodle files the pipeline cannot read with
    UNSUPPORTED_FORMAT; it must accept exactly what a library upload does."""
    worker_extensions = extract_worker_frozenset(
        WORKER_FILE_FORMATS_PATH, "SUPPORTED_EXTENSIONS"
    )

    assert worker_extensions == LIBRARY_SUPPORTED_EXTENSIONS, (
        "Supported extensions drift between worker and API. "
        f"Only in worker: {sorted(worker_extensions - LIBRARY_SUPPORTED_EXTENSIONS)}\n"
        f"Only in API: {sorted(LIBRARY_SUPPORTED_EXTENSIONS - worker_extensions)}"
    )
