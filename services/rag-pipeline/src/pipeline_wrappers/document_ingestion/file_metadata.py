"""Checks of the per-file metadata and upload filenames sent with an
ingestion submit, free of haystack imports so the logic is unit-testable
without the ML stack."""

import json
from typing import Any


class InvalidFileMetadataError(ValueError):
    pass


class MissingUploadFilenameError(ValueError):
    pass


def parse_file_metadata(file_metadata: str) -> list[dict[str, Any]]:
    """Parse the ``file_metadata`` JSON string into one dict per file.

    The metadata carries each file's ``file_id`` and display name onto its
    chunks, so a submit with unusable metadata must be rejected rather than
    indexed without it.

    :raises InvalidFileMetadataError: when the string is not JSON or not a
        list of objects.
    """
    try:
        parsed = json.loads(file_metadata)
    except json.JSONDecodeError as exc:
        raise InvalidFileMetadataError(
            f"file_metadata is not valid JSON ({exc}); expected a JSON list "
            f"of per-file objects, got {file_metadata[:200]!r}"
        ) from exc
    if not isinstance(parsed, list) or not all(
        isinstance(entry, dict) for entry in parsed
    ):
        raise InvalidFileMetadataError(
            f"file_metadata must be a JSON list of per-file objects, "
            f"got {type(parsed).__name__}: {file_metadata[:200]!r}"
        )
    return parsed


def require_upload_filenames(filenames: list[str | None]) -> list[str]:
    """The filenames of a submit's uploaded files, in upload order.

    Each upload is saved under its filename, so an upload without one cannot
    be indexed and the submit must be rejected.

    :raises MissingUploadFilenameError: when any upload has no filename.
    """
    missing = [position for position, name in enumerate(filenames) if not name]
    if missing:
        raise MissingUploadFilenameError(
            f"Uploaded files at positions {missing} (of {len(filenames)}) have "
            f"no filename; every uploaded file needs a filename to be saved"
        )
    return [name for name in filenames if name]
