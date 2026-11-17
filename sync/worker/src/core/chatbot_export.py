"""Building a chatbot archive from an export message.

The API sends everything the archive needs except the bytes: the manifest
fields it owns, the rendered settings text, the storage keys of the branding
images and library files, the Moodle courses and the library's file rules.
This module reads the objects from storage, places them with the naming
rules of chatbot_archive_format, and writes the zip entry by entry to a
local file, with manifest.json last. The caller uploads that file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TypedDict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from core.chatbot_archive_format import (
    CHATBOT_DIR,
    FILES_DIR,
    FORMAT_ID,
    IMPORT_MAX_ARCHIVE_BYTES,
    MANIFEST_NAME,
    MOODLE_DIR,
    NOT_IMPORTED_DIR,
    README_NAME,
    SCHEMA_VERSION,
    ExportError,
    ItemKind,
    NotImportableReason,
    moodle_display_name,
    sanitize_segment,
    unique_name,
)
from core.moodle_adapter import (
    ExportObject,
    MissingCourseCacheError,
    MoodleSourceAdapter,
)
from core.processors import default_registry
from storage.minio_client import MinioStorage

logger = logging.getLogger(__name__)

SETTINGS_NAME = "settings.md"
# objects are copied in chunks of this size, hashing as they go
COPY_CHUNK_BYTES = 8 * 1024 * 1024
# the longest gap between two progress messages during a long copy or
# upload, well under the API's 30-minute stale-job sweep
PROGRESS_INTERVAL_SECONDS = 300.0

# query parameters that carry a Moodle credential in a link
_CREDENTIAL_PARAMS = frozenset({"token", "wstoken", "sesskey"})
_URL_ATTRIBUTES = ("href", "src")
_SRCSET_ATTRIBUTE = "srcset"

_NOT_IMPORTED_REASON_TEXT = {
    NotImportableReason.UNSUPPORTED_TYPE: "its file type is not accepted by the library",
    NotImportableReason.TOO_LARGE: "it is larger than the library's per-file limit",
    NotImportableReason.NOT_A_COURSE_PACKAGE: (
        "it is a zip file that is not a SCORM, cmi5 or H5P package"
    ),
}
_SKIPPED_REASON_TEXT = {
    "file_not_found": "the library file no longer exists",
    "file_not_uploaded": "the library file never finished uploading",
    "url_not_found": "the web page is no longer in the library",
}


class ExportBranding(TypedDict):
    # storage keys of the branding images, None when not set
    avatar: str | None
    header_logo: str | None


class ExportFile(TypedDict):
    storage_path: str
    original_filename: str
    mime_type: str
    size: int
    is_free_text: bool
    knowledge_only: bool


class ExportSkippedSelection(TypedDict):
    selection: str
    reason: str


class ExportCourse(TypedDict):
    datasource_id: str
    owner_id: str
    moodle_domain: str
    course_id: str
    course_name: str
    last_synced_at: str


class ExportUrl(TypedDict):
    url: str
    crawl_depth: int
    max_pages: int


class LibraryRules(TypedDict):
    accepted_extensions: list[str]
    max_file_bytes: int


class ManifestBase(TypedDict):
    format: str
    schema_version: int
    source_timezone: str
    # chatbot settings, copied to the manifest as they are
    chatbot: dict[str, object]


class ExportMessage(TypedDict):
    """The export_jobs message, built by the API's ExportJobMessage."""

    job_id: str
    owner_id: str
    archive_key: str
    manifest_base: ManifestBase
    settings_markdown: str
    branding: ExportBranding
    files: list[ExportFile]
    skipped_selections: list[ExportSkippedSelection]
    moodle_courses: list[ExportCourse]
    urls: list[ExportUrl]
    library_rules: LibraryRules


class ManifestFile(TypedDict):
    path: str
    original_filename: str
    size: int
    sha256: str
    mime_type: str
    is_free_text: bool
    knowledge_only: bool


class ManifestMoodleItem(TypedDict):
    path: str
    display_name: str
    size: int
    sha256: str
    mime_type: str
    kind: str
    importable: bool
    not_importable_reason: str | None


class ManifestMoodleCourse(TypedDict):
    course_name: str
    moodle_url: str
    last_synced_at: str
    items: list[ManifestMoodleItem]


@dataclass(frozen=True)
class ArchiveSummary:
    size_bytes: int
    entry_count: int


class ExportCourseError(Exception):
    """An export failure tied to one course, reported with its name."""

    def __init__(self, code: ExportError, course_name: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.course_name = course_name


@dataclass
class _Progress:
    """Publishes ``Added <n> of <total> entries`` after each entry, and again
    during a long copy so the job never looks stale."""

    total: int
    on_progress: Callable[[str], None]
    clock: Callable[[], float]
    added: int = 0
    last_sent: float = field(default=float("-inf"))

    def entry_added(self) -> None:
        self.added += 1
        self._send()

    def heartbeat(self) -> None:
        if self.clock() - self.last_sent >= PROGRESS_INTERVAL_SECONDS:
            self._send()

    def _send(self) -> None:
        self.on_progress(f"Added {self.added} of {self.total} entries")
        self.last_sent = self.clock()


@dataclass
class _Folders:
    """Names already used per archive folder, so collisions get numbered."""

    taken: dict[str, set[str]] = field(default_factory=dict)

    def place(self, folder: str, name: str) -> str:
        used = self.taken.setdefault(folder, set())
        placed = unique_name(sanitize_segment(name), frozenset(used))
        used.add(placed)
        return f"{folder}/{placed}"


@dataclass(frozen=True)
class _MoodleCoursePlan:
    course: ExportCourse
    folder: str
    objects: list[ExportObject]


def scrub_credentials(html: str) -> str:
    """Remove token, wstoken and sesskey query parameters from every URL in
    href, src and srcset attributes."""
    soup = BeautifulSoup(html, "html.parser")
    changed = False
    for tag in soup.find_all(True):
        for attribute in _URL_ATTRIBUTES:
            value = tag.get(attribute)
            if isinstance(value, str):
                scrubbed = _scrub_url(value)
                if scrubbed != value:
                    tag[attribute] = scrubbed
                    changed = True
        srcset = tag.get(_SRCSET_ATTRIBUTE)
        if isinstance(srcset, str):
            scrubbed = _scrub_srcset(srcset)
            if scrubbed != srcset:
                tag[_SRCSET_ATTRIBUTE] = scrubbed
                changed = True
    return str(soup) if changed else html


def _scrub_url(url: str) -> str:
    parts = urlsplit(url)
    if not parts.query:
        return url
    query = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in query if k.lower() not in _CREDENTIAL_PARAMS]
    if len(kept) == len(query):
        return url
    return urlunsplit(parts._replace(query=urlencode(kept)))


def _scrub_srcset(srcset: str) -> str:
    candidates = []
    for candidate in srcset.split(","):
        url, _, descriptor = candidate.strip().partition(" ")
        scrubbed = _scrub_url(url)
        candidates.append(f"{scrubbed} {descriptor}".strip())
    return ", ".join(candidates)


def empty_directory(path: Path) -> None:
    """Delete everything under path, creating it when missing. Removes the
    temp files a crashed export left behind."""
    path.mkdir(parents=True, exist_ok=True)
    for child in path.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def _extension(name: str) -> str:
    suffix = Path(name).suffix
    return suffix.lower()


def _mime_type(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _branding_path(chatbot: dict[str, object], key: str) -> str | None:
    value = chatbot.get(key)
    if value is None or isinstance(value, str):
        return value
    raise ValueError(f"manifest_base.chatbot.{key} must be a string or null")


def _not_importable_reason(
    name: str, size: int, is_plain_zip: bool, rules: LibraryRules
) -> NotImportableReason | None:
    if _extension(name) not in rules["accepted_extensions"]:
        return NotImportableReason.UNSUPPORTED_TYPE
    if size > rules["max_file_bytes"]:
        return NotImportableReason.TOO_LARGE
    if is_plain_zip:
        return NotImportableReason.NOT_A_COURSE_PACKAGE
    return None


class _ArchiveWriter:
    """Writes entries into an open zip, hashing and reporting progress."""

    def __init__(
        self,
        zf: zipfile.ZipFile,
        storage: MinioStorage,
        bucket: str,
        date_time: tuple[int, int, int, int, int, int],
        progress: _Progress,
        check_cancelled: Callable[[], None],
    ) -> None:
        self._zf = zf
        self._storage = storage
        self._bucket = bucket
        self._date_time = date_time
        self._progress = progress
        self._check_cancelled = check_cancelled

    def _info(self, path: str) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(path, date_time=self._date_time)
        info.compress_type = zipfile.ZIP_STORED
        return info

    def write_bytes(self, path: str, data: bytes) -> tuple[int, str]:
        """Write an entry from memory; returns (size, sha256)."""
        self._check_cancelled()
        self._zf.writestr(self._info(path), data)
        self._progress.entry_added()
        return len(data), hashlib.sha256(data).hexdigest()

    def write_object(self, path: str, key: str) -> tuple[int, str]:
        """Copy a storage object into an entry; returns (size, sha256)."""
        self._check_cancelled()
        digest = hashlib.sha256()
        size = 0
        response = self._storage.open_object(self._bucket, key)
        try:
            with self._zf.open(self._info(path), "w", force_zip64=True) as entry:
                while chunk := response.read(COPY_CHUNK_BYTES):
                    entry.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                    self._progress.heartbeat()
        finally:
            response.close()
            response.release_conn()
        self._progress.entry_added()
        return size, digest.hexdigest()

    def write_file(self, path: str, local_path: Path) -> tuple[int, str]:
        """Copy a local file into an entry; returns (size, sha256)."""
        self._check_cancelled()
        digest = hashlib.sha256()
        size = 0
        with (
            local_path.open("rb") as source,
            self._zf.open(self._info(path), "w", force_zip64=True) as entry,
        ):
            while chunk := source.read(COPY_CHUNK_BYTES):
                entry.write(chunk)
                digest.update(chunk)
                size += len(chunk)
                self._progress.heartbeat()
        self._progress.entry_added()
        return size, digest.hexdigest()

    def read_object(self, key: str) -> bytes:
        response = self._storage.open_object(self._bucket, key)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def download_object(self, key: str, local_path: Path) -> None:
        response = self._storage.open_object(self._bucket, key)
        try:
            with local_path.open("wb") as target:
                while chunk := response.read(COPY_CHUNK_BYTES):
                    target.write(chunk)
                    self._progress.heartbeat()
        finally:
            response.close()
            response.release_conn()


def build_archive(
    message: ExportMessage,
    *,
    storage: MinioStorage,
    bucket: str,
    moodle_adapter: MoodleSourceAdapter,
    out_path: Path,
    exported_at: datetime,
    on_progress: Callable[[str], None],
    check_cancelled: Callable[[], None],
    clock: Callable[[], float],
) -> ArchiveSummary:
    """Write the archive of an export message to out_path.

    check_cancelled runs before each entry and raises to stop. Raises
    ExportCourseError when a course has no cache; storage errors propagate.
    """
    chatbot = message["manifest_base"]["chatbot"]
    avatar_path = _branding_path(chatbot, "avatar_path")
    header_logo_path = _branding_path(chatbot, "header_logo_path")
    branding = [
        (path, key)
        for path, key in (
            (avatar_path, message["branding"]["avatar"]),
            (header_logo_path, message["branding"]["header_logo"]),
        )
        if path is not None and key is not None
    ]

    folders = _Folders()
    course_plans = [
        _plan_course(course, folders, moodle_adapter)
        for course in message["moodle_courses"]
    ]
    # settings, branding, files, Moodle items, README and manifest
    total = (
        1
        + len(branding)
        + len(message["files"])
        + sum(len(plan.objects) for plan in course_plans)
        + 2
    )
    progress = _Progress(total=total, on_progress=on_progress, clock=clock)
    date_time = exported_at.timetuple()[:6]

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED) as zf:
        writer = _ArchiveWriter(
            zf, storage, bucket, date_time, progress, check_cancelled
        )
        writer.write_bytes(
            f"{CHATBOT_DIR}/{SETTINGS_NAME}",
            message["settings_markdown"].encode("utf-8"),
        )
        for path, key in branding:
            writer.write_object(path, key)

        manifest_files = [
            _write_library_file(file, folders, writer) for file in message["files"]
        ]
        # ends in .zip: the course package check only accepts .zip paths
        temp_path = out_path.with_name(f"{out_path.stem}.item.zip")
        try:
            manifest_courses = [
                _write_course(
                    plan, folders, writer, message["library_rules"], temp_path
                )
                for plan in course_plans
            ]
        finally:
            temp_path.unlink(missing_ok=True)

        manifest = {
            **message["manifest_base"],
            "exported_at": exported_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "files": manifest_files,
            "moodle_courses": manifest_courses,
            "urls": message["urls"],
        }
        writer.write_bytes(
            README_NAME,
            _readme(message, manifest_courses, exported_at).encode("utf-8"),
        )
        writer.write_bytes(
            MANIFEST_NAME,
            json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )

    return ArchiveSummary(size_bytes=out_path.stat().st_size, entry_count=total)


def _plan_course(
    course: ExportCourse, folders: _Folders, moodle_adapter: MoodleSourceAdapter
) -> _MoodleCoursePlan:
    try:
        objects = moodle_adapter.list_course_objects_for_export(course)
    except MissingCourseCacheError as e:
        raise ExportCourseError(
            ExportError.MISSING_COURSE_CACHE, course["course_name"], str(e)
        ) from e
    folder = folders.place(MOODLE_DIR, course["course_name"])
    return _MoodleCoursePlan(course=course, folder=folder, objects=objects)


def _write_library_file(
    file: ExportFile, folders: _Folders, writer: _ArchiveWriter
) -> ManifestFile:
    path = folders.place(FILES_DIR, file["original_filename"])
    size, sha256 = writer.write_object(path, file["storage_path"])
    return {
        "path": path,
        "original_filename": file["original_filename"],
        "size": size,
        "sha256": sha256,
        "mime_type": file["mime_type"],
        "is_free_text": file["is_free_text"],
        "knowledge_only": file["knowledge_only"],
    }


def _write_course(
    plan: _MoodleCoursePlan,
    folders: _Folders,
    writer: _ArchiveWriter,
    rules: LibraryRules,
    temp_path: Path,
) -> ManifestMoodleCourse:
    course_name = plan.course["course_name"]
    items = [
        _write_moodle_item(
            obj, course_name, plan.folder, folders, writer, rules, temp_path
        )
        for obj in plan.objects
    ]
    return {
        "course_name": course_name,
        "moodle_url": plan.course["moodle_domain"],
        "last_synced_at": plan.course["last_synced_at"],
        "items": items,
    }


def _write_moodle_item(
    obj: ExportObject,
    course_name: str,
    course_folder: str,
    folders: _Folders,
    writer: _ArchiveWriter,
    rules: LibraryRules,
    temp_path: Path,
) -> ManifestMoodleItem:
    display_name = sanitize_segment(
        moodle_display_name(obj["filename"], course_name, obj["is_text"])
    )

    if obj["is_text"]:
        html = writer.read_object(obj["key"]).decode("utf-8")
        path = folders.place(course_folder, display_name)
        size, sha256 = writer.write_bytes(path, scrub_credentials(html).encode("utf-8"))
        return _moodle_item(path, size, sha256, ItemKind.TEXT, None)

    extension = _extension(display_name)
    is_zip = extension == ".zip"
    if is_zip:
        # the package check reads the zip's file list, at the end of the file
        writer.download_object(obj["key"], temp_path)
        is_package = default_registry.find(temp_path) is not None
    else:
        is_package = extension == ".h5p"
    kind = ItemKind.PACKAGE if is_package else ItemKind.ATTACHMENT
    reason = _not_importable_reason(
        display_name, obj["size"], is_zip and not is_package, rules
    )
    folder = course_folder if reason is None else f"{course_folder}/{NOT_IMPORTED_DIR}"
    path = folders.place(folder, display_name)
    if is_zip:
        size, sha256 = writer.write_file(path, temp_path)
        temp_path.unlink()
    else:
        size, sha256 = writer.write_object(path, obj["key"])
    return _moodle_item(path, size, sha256, kind, reason)


def _moodle_item(
    path: str,
    size: int,
    sha256: str,
    kind: ItemKind,
    reason: NotImportableReason | None,
) -> ManifestMoodleItem:
    # the placed name, with its collision suffix when it has one
    display_name = path.rsplit("/", 1)[1]
    return {
        "path": path,
        "display_name": display_name,
        "size": size,
        "sha256": sha256,
        "mime_type": _mime_type(display_name),
        "kind": kind.value,
        "importable": reason is None,
        "not_importable_reason": reason.value if reason is not None else None,
    }


def _readme(
    message: ExportMessage,
    courses: list[ManifestMoodleCourse],
    exported_at: datetime,
) -> str:
    chatbot = message["manifest_base"]["chatbot"]
    name = str(chatbot.get("name"))
    max_file_mib = message["library_rules"]["max_file_bytes"] // (1024 * 1024)
    lines = [
        f"# {name}",
        "",
        f'This archive is an export of the chatbot "{name}" from Alice, made on '
        f"{exported_at.strftime('%Y-%m-%d %H:%M')} UTC. It uses the Alice chatbot "
        f"archive format `{FORMAT_ID}`, schema version {SCHEMA_VERSION}.",
        "",
        "Another Alice instance can import it as a new chatbot when the archive "
        f"is at most {IMPORT_MAX_ARCHIVE_BYTES // (1024 * 1024)} MiB.",
        "",
        "## Contents",
        "",
        f"- `{MANIFEST_NAME}`: the description of this archive that Alice reads "
        "to import it.",
        f"- `{CHATBOT_DIR}/{SETTINGS_NAME}`: the chatbot's settings, in readable "
        "form. The avatar and header logo are next to it when the chatbot has "
        "them.",
        f"- `{FILES_DIR}/`: the library files the chatbot uses, as they were "
        "uploaded. Free-text entries are `.txt` files.",
        f"- `{MOODLE_DIR}/<course name>/`: the content of each Moodle course: "
        "section, activity and glossary text as HTML pages, and the attached "
        "files. SCORM, H5P and cmi5 packages are kept as they are.",
        f"- `{MOODLE_DIR}/<course name>/{NOT_IMPORTED_DIR}/`: course files Alice "
        "does not import, listed below.",
        "",
        "Links and images inside the course pages still point to the Moodle "
        "site they come from.",
        "",
        "## Moodle courses",
        "",
    ]
    if courses:
        lines += [
            f"- {course['course_name']} ({course['moodle_url']}): content from "
            f"the sync of {course['last_synced_at']}."
            for course in courses
        ]
    else:
        lines.append("None.")

    not_imported = [
        (item["path"], NotImportableReason(item["not_importable_reason"]))
        for course in courses
        for item in course["items"]
        if item["not_importable_reason"] is not None
    ]
    lines += ["", "## Not imported", ""]
    if not_imported:
        lines += [
            f"- `{path}`: {_NOT_IMPORTED_REASON_TEXT[reason]}"
            for path, reason in not_imported
        ]
        lines += [
            "",
            f"The library's per-file limit is {max_file_mib} MiB.",
        ]
    else:
        lines.append("None.")

    lines += ["", "## Web pages", ""]
    if message["urls"]:
        lines.append(
            "Web pages are exported as addresses only. Alice fetches them again "
            "on import."
        )
        lines.append("")
        lines += [
            f"- {url['url']} (crawl depth {url['crawl_depth']}, up to "
            f"{url['max_pages']} pages)"
            for url in message["urls"]
        ]
    else:
        lines.append("None.")

    if message["skipped_selections"]:
        lines += ["", "## Left out of this export", ""]
        lines += [
            f"- `{skipped['selection']}`: "
            f"{_SKIPPED_REASON_TEXT.get(skipped['reason'], skipped['reason'])}"
            for skipped in message["skipped_selections"]
        ]

    lines += [
        "",
        "## Never exported",
        "",
        "- Passwords, API tokens, Moodle tokens and other credentials.",
        "- Conversations, usage counters and supervised session records.",
        "- Search indexes: the importing instance indexes the content again.",
        "- The content of web pages: only their addresses.",
        "",
    ]
    return "\n".join(lines)
