"""Stable rules of the chatbot archive format (schema version 2).

Vendored verbatim into the sync worker (sync/worker/src/core/) because the
API and the worker are separate Python packages and can't import each other.
api/app/tests/services/test_chatbot_archive_contract.py pins the two copies
and fails CI on drift. Standard library only.

Holds only rules both sides need to build or read the same archive: the
format id and version, folder names, the import size cap, the item kind,
not-importable reason and export error code values, and the naming rules.
A change an older importer would misread (a new required field, a new enum
value, a changed meaning) bumps SCHEMA_VERSION.
"""

from __future__ import annotations

import posixpath
from enum import StrEnum

FORMAT_ID = "alice-chatbot-archive"
SCHEMA_VERSION = 2

MANIFEST_NAME = "manifest.json"
README_NAME = "README.md"
CHATBOT_DIR = "chatbot"
FILES_DIR = "files"
MOODLE_DIR = "moodle"
NOT_IMPORTED_DIR = "not-imported"

# a format constant: every Alice instance refuses larger archives on import
IMPORT_MAX_ARCHIVE_BYTES = 100 * 1024 * 1024

# longest file or folder name, in UTF-8 bytes
MAX_NAME_BYTES = 255

# characters invalid in a file name on Windows or macOS
_INVALID_NAME_CHARS = frozenset('<>:"/\\|?*')
_REPLACEMENT = "_"
_MOODLE_PATH_SEPARATOR = " > "
_DISPLAY_NAME_SEPARATOR = " - "


class ItemKind(StrEnum):
    """What a Moodle item of the archive is."""

    # section, activity or glossary text, as HTML
    TEXT = "text"
    # a file attached to an activity
    ATTACHMENT = "attachment"
    # an H5P file, or a SCORM or cmi5 zip
    PACKAGE = "package"


class NotImportableReason(StrEnum):
    """Why a Moodle item sits in a course's not-imported folder."""

    # its extension is not accepted by the library
    UNSUPPORTED_TYPE = "unsupported_type"
    # it is over the library's per-file limit
    TOO_LARGE = "too_large"
    # a zip that is not a SCORM, cmi5 or H5P package
    NOT_A_COURSE_PACKAGE = "not_a_course_package"


class ExportError(StrEnum):
    """error_code of a failed export job."""

    # a selected course has no course manifest in the sync cache
    MISSING_COURSE_CACHE = "missing_course_cache"
    # object storage or local disk failed
    STORAGE_ERROR = "storage_error"
    UNEXPECTED = "unexpected"


def _is_invalid_char(char: str) -> bool:
    return char in _INVALID_NAME_CHARS or ord(char) < 32 or ord(char) == 127


def _split_extension(name: str) -> tuple[str, str]:
    """(stem, extension) of a name. An extension that alone fills the byte
    limit is kept in the stem, so it can be truncated."""
    stem, extension = posixpath.splitext(name)
    if len(extension.encode("utf-8")) >= MAX_NAME_BYTES:
        return name, ""
    return stem, extension


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Longest prefix of text that fits max_bytes, never splitting a
    character."""
    return text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")


def _fit_name(stem: str, extension: str) -> str:
    """stem + extension cut to MAX_NAME_BYTES by shortening the stem, with
    trailing dots and spaces removed."""
    budget = MAX_NAME_BYTES - len(extension.encode("utf-8"))
    name = (_truncate_utf8(stem, budget) + extension).rstrip(". ")
    return name or _REPLACEMENT


def sanitize_segment(name: str) -> str:
    """A path segment or library name that is valid on Windows and macOS.

    Replaces ``< > : " / \\ | ? *`` and control characters with ``_``,
    removes trailing dots and spaces, and cuts the name to 255 UTF-8 bytes,
    keeping the extension. A name left empty becomes ``_``.
    """
    cleaned = "".join(_REPLACEMENT if _is_invalid_char(c) else c for c in name)
    stem, extension = _split_extension(cleaned.rstrip(". "))
    return _fit_name(stem, extension)


def unique_name(name: str, taken: frozenset[str]) -> str:
    """``name``, or ``name`` with `` (2)``, `` (3)`` ... before its extension
    when the folder already holds it.

    ``taken`` holds the names already in the folder. Names are compared
    case-insensitively, since Windows and macOS folders are. The result
    still fits 255 UTF-8 bytes.
    """
    used = {existing.casefold() for existing in taken}
    if name.casefold() not in used:
        return name
    stem, extension = _split_extension(name)
    number = 2
    while True:
        candidate = _fit_name(stem, f" ({number}){extension}")
        if candidate.casefold() not in used:
            return candidate
        number += 1


def moodle_display_name(manifest_filename: str, course_name: str, is_text: bool) -> str:
    """Name of a Moodle item in the archive, from its course manifest
    ``filename`` (for example ``Biology > Lab 2 > protocol.pdf``).

    1. Remove the leading ``<course name> > ``; when the cached name starts
       with another course name (the course was renamed in Moodle after its
       last content sync), remove everything up to the first `` > ``.
    2. Replace each remaining `` > `` with `` - ``.
    3. Append ``.html`` for text items; attachments and packages already
       end with their file name.

    The result is not sanitized; callers pass it through sanitize_segment.
    """
    prefix = f"{course_name}{_MOODLE_PATH_SEPARATOR}"
    if manifest_filename.startswith(prefix):
        rest = manifest_filename[len(prefix) :]
    else:
        _, separator, after = manifest_filename.partition(_MOODLE_PATH_SEPARATOR)
        rest = after if separator else manifest_filename
    display_name = rest.replace(_MOODLE_PATH_SEPARATOR, _DISPLAY_NAME_SEPARATOR)
    return f"{display_name}.html" if is_text else display_name
