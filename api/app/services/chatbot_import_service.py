"""Importing a chatbot archive as a new chatbot of the importing user.

All-or-nothing, in four stages run in one thread with one session:

1. Archive gates fail fast with one problem: zip safety, entry count, the
   manifest's format and schema version, then its structure.
2. Item validation collects every problem: chatbot fields, files and Moodle
   items against the library rules, branding images by their bytes, URLs
   against the URL rules and the page budgets. Nothing is written yet.
3. Dedup lookup: files whose content is already in the importer's library,
   and URLs already in it, are reused.
4. Creation through the existing committing code paths, then the
   knowledge_only merge on reused files. Every created item is tracked, and
   any failure undoes them in reverse order before re-raising.

The route triggers the reindex afterwards, on the event loop.
"""

import hashlib
import json
import logging
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import BinaryIO
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlmodel import Session, SQLModel

from app.api_v2.routes.chatbots.schemas import (
    ChatbotImportReport,
    ImportProblem,
    UrlCrawlSettings,
    UrlSettingsDifference,
)
from app.core.config import settings
from app.core.storage import StorageManager, get_library_file_path
from app.models.enums import (
    FileStatus,
    ImportProblemReason,
    ImportScheduleOutcome,
    InterfaceLanguage,
    ReindexFrequency,
)
from app.models.tables import (
    Chatbot,
    ChatbotFields,
    DataSource,
    LibraryUrl,
    UploadedFile,
    User,
)
from app.repositories.chatbot import ChatbotRepository
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.repositories.uploaded_file import UploadedFileRepository
from app.services.branding_service import (
    BrandingService,
    ImageTooLargeError,
    InvalidImageError,
    check_branding_image,
)
from app.services.chatbot_archive_format import (
    FORMAT_ID,
    MANIFEST_NAME,
    SCHEMA_VERSION,
    sanitize_segment,
)
from app.services.chatbot_archive_models import (
    ArchiveManifest,
    ManifestReindexSchedule,
    validate_chatbot_fields,
)
from app.services.chatbot_service import (
    ChatbotService,
    dump_opening_question,
    dump_prompt_suggestions,
)
from app.services.file_upload_service import file_upload_manager, format_bytes
from app.services.library_service import LibraryService
from app.services.scheduler_service import scheduler_service
from app.services.selection_service import SelectionService
from app.services.url_sources import (
    LibraryUrlRejectedError,
    UrlLimits,
    crawl_page_budget,
    normalize_library_url,
    page_budget,
    url_limits,
    validate_crawl_settings,
    validate_library_url,
)

logger = logging.getLogger(__name__)

# provisional limits, see the design's open questions
IMPORT_MAX_ENTRIES = 10_000
IMPORT_MAX_UNPACKED_BYTES = 300 * 1024 * 1024

IMPORT_TAG = "import"

_FILE_TYPE_MASK = 0o170000
_SYMLINK_TYPE = 0o120000


@dataclass(frozen=True)
class ImportCreated:
    chatbot_id: UUID
    # reindex_started and reindex_error are filled by the route
    report: ChatbotImportReport


@dataclass(frozen=True)
class ImportRejected:
    problems: list[ImportProblem]


ImportOutcome = ImportCreated | ImportRejected


class ImportStorageError(RuntimeError):
    """An object could not be stored during an import."""


class _ArchiveRejected(Exception):
    """An archive gate refused the archive; carries its one problem."""

    def __init__(self, problem: ImportProblem) -> None:
        super().__init__(problem.detail)
        self.problem = problem


def _gate_problem(
    reason: ImportProblemReason, item: str, detail: str
) -> _ArchiveRejected:
    return _ArchiveRejected(ImportProblem(item=item, reason=reason, detail=detail))


class _ArchiveReader:
    """Reads the members of a gated zip, counting the bytes it unpacks.

    A member read again is counted once.
    """

    def __init__(self, zf: zipfile.ZipFile) -> None:
        self._zf = zf
        self._names = set(zf.namelist())
        self._counted: set[str] = set()
        self._unpacked = 0

    def has(self, path: str) -> bool:
        return path in self._names

    def declared_size(self, path: str) -> int:
        return self._zf.getinfo(path).file_size

    def read(self, path: str) -> bytes:
        try:
            data = self._zf.read(path)
        except (zipfile.BadZipFile, OSError, EOFError) as e:
            raise _gate_problem(
                ImportProblemReason.NOT_A_ZIP, path, f"corrupt member: {e}"
            ) from e
        if path not in self._counted:
            self._counted.add(path)
            self._unpacked += len(data)
            if self._unpacked > IMPORT_MAX_UNPACKED_BYTES:
                raise _gate_problem(
                    ImportProblemReason.UNPACKED_TOO_LARGE,
                    path,
                    f"more than {IMPORT_MAX_UNPACKED_BYTES} bytes unpacked",
                )
        return data


def _is_unsafe(info: zipfile.ZipInfo) -> bool:
    name = info.filename
    parts = name.replace("\\", "/").split("/")
    is_symlink = (info.external_attr >> 16) & _FILE_TYPE_MASK == _SYMLINK_TYPE
    return (
        name.startswith(("/", "\\"))
        or (len(name) > 1 and name[1] == ":")
        or ".." in parts
        or is_symlink
    )


def _validation_summary(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in e['loc'])}: {e['msg']}"
        for e in error.errors()[:5]
    )


def _listed_members(manifest: ArchiveManifest) -> list[str]:
    """Members import reads: files, importable Moodle items, branding."""
    paths = [f.path for f in manifest.files]
    paths += [
        item.path
        for course in manifest.moodle_courses
        for item in course.items
        if item.importable
    ]
    paths += [
        p
        for p in (manifest.chatbot.avatar_path, manifest.chatbot.header_logo_path)
        if p is not None
    ]
    return paths


def _open_archive(archive: BinaryIO) -> tuple[_ArchiveReader, ArchiveManifest]:
    """Run the archive gates; raise _ArchiveRejected with the first problem."""
    try:
        zf = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as e:
        raise _gate_problem(ImportProblemReason.NOT_A_ZIP, "archive", str(e)) from e

    infos = zf.infolist()
    if len(infos) > IMPORT_MAX_ENTRIES:
        raise _gate_problem(
            ImportProblemReason.TOO_MANY_ENTRIES,
            "archive",
            f"{len(infos)} entries, at most {IMPORT_MAX_ENTRIES}",
        )
    seen: set[str] = set()
    for info in infos:
        if _is_unsafe(info):
            raise _gate_problem(
                ImportProblemReason.UNSAFE_PATH, info.filename, "unsafe entry"
            )
        if info.filename in seen:
            raise _gate_problem(
                ImportProblemReason.DUPLICATE_ENTRY, info.filename, "duplicate name"
            )
        seen.add(info.filename)
    if MANIFEST_NAME not in seen:
        raise _gate_problem(
            ImportProblemReason.MISSING_MANIFEST, MANIFEST_NAME, "no manifest"
        )

    reader = _ArchiveReader(zf)
    raw = reader.read(MANIFEST_NAME)
    try:
        data = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise _gate_problem(
            ImportProblemReason.INVALID_MANIFEST, MANIFEST_NAME, str(e)
        ) from e
    if not isinstance(data, dict):
        raise _gate_problem(
            ImportProblemReason.INVALID_MANIFEST, MANIFEST_NAME, "not a JSON object"
        )
    # format and version first: a newer version may have another structure
    if data.get("format") != FORMAT_ID:
        raise _gate_problem(
            ImportProblemReason.UNSUPPORTED_FORMAT,
            MANIFEST_NAME,
            f"format {data.get('format')!r}, expected {FORMAT_ID!r}",
        )
    version = data.get("schema_version")
    if isinstance(version, int) and not isinstance(version, bool):
        if version > SCHEMA_VERSION:
            raise _gate_problem(
                ImportProblemReason.NEWER_SCHEMA_VERSION,
                MANIFEST_NAME,
                f"the archive has schema version {version}, this instance reads "
                f"up to version {SCHEMA_VERSION}",
            )
    try:
        manifest = ArchiveManifest.model_validate_json(raw)
    except ValidationError as e:
        raise _gate_problem(
            ImportProblemReason.INVALID_MANIFEST,
            MANIFEST_NAME,
            _validation_summary(e),
        ) from e

    declared = sum(
        reader.declared_size(path)
        for path in set(_listed_members(manifest))
        if reader.has(path)
    )
    if declared > IMPORT_MAX_UNPACKED_BYTES:
        raise _gate_problem(
            ImportProblemReason.UNPACKED_TOO_LARGE,
            "archive",
            f"{declared} bytes unpacked, at most {IMPORT_MAX_UNPACKED_BYTES}",
        )
    return reader, manifest


@dataclass(frozen=True)
class _FileCandidate:
    """One file or importable Moodle item the archive brings."""

    path: str
    library_name: str
    sha256: str
    size: int
    mime_type: str
    is_free_text: bool
    knowledge_only: bool
    tags: list[str]


@dataclass(frozen=True)
class _FileTarget:
    """A file the new chatbot selects: a new copy, or a reused library file."""

    candidate: _FileCandidate
    # any copy of it in the archive is knowledge only
    knowledge_only: bool
    reused: UploadedFile | None


@dataclass(frozen=True)
class _UrlTarget:
    url: str
    crawl_depth: int
    max_pages: int
    reused: LibraryUrl | None


@dataclass(frozen=True)
class _ImportPlan:
    files: list[_FileTarget]
    urls: list[_UrlTarget]
    avatar: bytes | None
    header_logo: bytes | None
    items_not_imported: int


def _check_member(
    reader: _ArchiveReader, path: str, library_name: str
) -> tuple[list[ImportProblem], bytes | None]:
    """The member's bytes, or the problems that keep it out of the library."""
    if not reader.has(path):
        return [
            ImportProblem(
                item=path,
                reason=ImportProblemReason.MISSING_MEMBER,
                detail="listed in the manifest but not in the archive",
            )
        ], None
    size = reader.declared_size(path)
    problem = file_upload_manager.check_library_file(library_name, size)
    if problem is not None:
        detail = (
            file_upload_manager.file_extension(library_name) or "no extension"
            if problem.value == ImportProblemReason.UNSUPPORTED_TYPE
            else f"{size} bytes"
        )
        return [
            ImportProblem(
                item=path, reason=ImportProblemReason(problem.value), detail=detail
            )
        ], None
    data = reader.read(path)
    is_zip = file_upload_manager.file_extension(library_name) == ".zip"
    if is_zip and not file_upload_manager.is_course_package(data):
        return [
            ImportProblem(
                item=path,
                reason=ImportProblemReason.NOT_A_COURSE_PACKAGE,
                detail="a zip that is not a SCORM, cmi5 or H5P package",
            )
        ], None
    return [], data


def _check_image(
    reader: _ArchiveReader, path: str | None, label: str
) -> tuple[list[ImportProblem], bytes | None]:
    if path is None:
        return [], None
    if not reader.has(path):
        return [
            ImportProblem(
                item=path,
                reason=ImportProblemReason.MISSING_MEMBER,
                detail="listed in the manifest but not in the archive",
            )
        ], None
    data = reader.read(path)
    try:
        check_branding_image(data, label)
    except InvalidImageError as e:
        return [
            ImportProblem(
                item=path, reason=ImportProblemReason.INVALID_IMAGE, detail=str(e)
            )
        ], None
    except ImageTooLargeError as e:
        return [
            ImportProblem(
                item=path, reason=ImportProblemReason.IMAGE_TOO_LARGE, detail=str(e)
            )
        ], None
    return [], data


def _file_candidates(
    reader: _ArchiveReader, manifest: ArchiveManifest
) -> tuple[list[_FileCandidate], list[ImportProblem]]:
    candidates: list[_FileCandidate] = []
    problems: list[ImportProblem] = []
    for file in manifest.files:
        library_name = sanitize_segment(file.original_filename)
        file_problems, data = _check_member(reader, file.path, library_name)
        problems += file_problems
        if data is not None:
            candidates.append(
                _FileCandidate(
                    path=file.path,
                    library_name=library_name,
                    sha256=hashlib.sha256(data).hexdigest(),
                    size=len(data),
                    mime_type=file.mime_type,
                    is_free_text=file.is_free_text,
                    knowledge_only=file.knowledge_only,
                    tags=[IMPORT_TAG],
                )
            )
    for course in manifest.moodle_courses:
        for item in course.items:
            if not item.importable:
                continue
            library_name = sanitize_segment(
                f"{course.course_name} - {item.display_name}"
            )
            item_problems, data = _check_member(reader, item.path, library_name)
            problems += item_problems
            if data is not None:
                candidates.append(
                    _FileCandidate(
                        path=item.path,
                        library_name=library_name,
                        sha256=hashlib.sha256(data).hexdigest(),
                        size=len(data),
                        mime_type=item.mime_type,
                        is_free_text=False,
                        knowledge_only=False,
                        tags=[IMPORT_TAG, course.course_name],
                    )
                )
    return candidates, problems


def _file_targets(
    session: Session, candidates: list[_FileCandidate], file_pool: DataSource | None
) -> list[_FileTarget]:
    """Collapse duplicates inside the archive and find reusable library files.

    Duplicates keep the first occurrence and are knowledge only when any
    copy is.
    """
    groups: dict[tuple[str, bool], list[_FileCandidate]] = {}
    for candidate in candidates:
        key = (candidate.sha256, candidate.is_free_text)
        groups.setdefault(key, []).append(candidate)
    file_repo = UploadedFileRepository(session)
    return [
        _FileTarget(
            candidate=group[0],
            knowledge_only=any(c.knowledge_only for c in group),
            reused=(
                file_repo.find_reusable(file_pool.id, sha256, is_free_text)
                if file_pool is not None
                else None
            ),
        )
        for (sha256, is_free_text), group in groups.items()
    ]


def _url_targets(
    manifest: ArchiveManifest, url_pool: DataSource | None, limits: UrlLimits
) -> tuple[list[_UrlTarget], list[ImportProblem]]:
    """Validate the archive's URLs against the importer's limits; an address
    already in the importer's pool is reused with the importer's crawl
    settings."""
    existing = (
        {
            normalize_library_url(library_url.url): library_url
            for library_url in url_pool.library_urls
        }
        if url_pool is not None
        else {}
    )
    targets: list[_UrlTarget] = []
    problems: list[ImportProblem] = []
    seen: set[str] = set()
    for entry in manifest.urls:
        try:
            url = validate_library_url(entry.url)
        except LibraryUrlRejectedError as e:
            problems.append(
                ImportProblem(
                    item=entry.url,
                    reason=ImportProblemReason.INVALID_URL,
                    detail=f"{e.reason.value}: {e.detail}",
                )
            )
            continue
        if url in seen:
            continue
        seen.add(url)
        reused = existing.get(url)
        if reused is None:
            try:
                validate_crawl_settings(entry.crawl_depth, entry.max_pages, limits)
            except HTTPException as e:
                problems.append(
                    ImportProblem(
                        item=entry.url,
                        reason=ImportProblemReason.INVALID_CRAWL_SETTINGS,
                        detail=str(e.detail),
                    )
                )
                continue
        targets.append(
            _UrlTarget(
                url=url,
                crawl_depth=entry.crawl_depth,
                max_pages=entry.max_pages,
                reused=reused,
            )
        )

    # page budgets at the effective settings: the importer's for a reused
    # address, the archive's for a new one
    chatbot_pages = sum(
        page_budget(t.reused)
        if t.reused is not None
        else crawl_page_budget(t.crawl_depth, t.max_pages)
        for t in targets
    )
    if chatbot_pages > limits.chatbot_pages:
        problems.append(
            ImportProblem(
                item="urls",
                reason=ImportProblemReason.PAGE_BUDGET_EXCEEDED,
                detail=f"the chatbot's web pages need {chatbot_pages} pages, a "
                f"chatbot may use at most {limits.chatbot_pages}",
            )
        )
    library_pages = sum(page_budget(u) for u in existing.values()) + sum(
        crawl_page_budget(t.crawl_depth, t.max_pages)
        for t in targets
        if t.reused is None
    )
    if library_pages > limits.library_pages:
        problems.append(
            ImportProblem(
                item="urls",
                reason=ImportProblemReason.PAGE_BUDGET_EXCEEDED,
                detail=f"the library would hold {library_pages} web pages, at "
                f"most {limits.library_pages}",
            )
        )
    return targets, problems


def _storage_problems(
    session: Session, targets: list[_FileTarget], file_pool: DataSource | None
) -> list[ImportProblem]:
    """The new copies must fit in the library storage limit; reused files
    are already counted."""
    used = (
        UploadedFileRepository(session).total_size(file_pool.id)
        if file_pool is not None
        else 0
    )
    added = sum(t.candidate.size for t in targets if t.reused is None)
    limit = settings.LIBRARY_STORAGE_LIMIT_BYTES
    if used + added <= limit:
        return []
    free = max(limit - used, 0)
    return [
        ImportProblem(
            item="files",
            reason=ImportProblemReason.STORAGE_LIMIT_EXCEEDED,
            detail=f"the files need {format_bytes(added)} but only "
            f"{format_bytes(free)} of {format_bytes(limit)} is free",
        )
    ]


def _plan_import(
    session: Session, user: User, reader: _ArchiveReader, manifest: ArchiveManifest
) -> _ImportPlan | ImportRejected:
    """Validate every item and find what can be reused. Writes nothing."""
    library = LibraryService(session)
    problems = validate_chatbot_fields(manifest.chatbot)
    candidates, file_problems = _file_candidates(reader, manifest)
    problems += file_problems
    avatar_problems, avatar = _check_image(
        reader, manifest.chatbot.avatar_path, "Avatar"
    )
    logo_problems, header_logo = _check_image(
        reader, manifest.chatbot.header_logo_path, "Header logo"
    )
    problems += avatar_problems + logo_problems
    if manifest.urls and not settings.URL_SOURCES_ENABLED:
        urls: list[_UrlTarget] = []
        problems.append(
            ImportProblem(
                item="urls",
                reason=ImportProblemReason.URLS_DISABLED,
                detail=f"The archive has {len(manifest.urls)} web page(s) and "
                "web pages are turned off on this server "
                "(URL_SOURCES_ENABLED=false)",
            )
        )
    else:
        urls, url_problems = _url_targets(
            manifest, library.get_url_pool(user), url_limits(user)
        )
        problems += url_problems
    file_pool = library.get_file_pool(user)
    files = _file_targets(session, candidates, file_pool)
    problems += _storage_problems(session, files, file_pool)
    if problems:
        return ImportRejected(problems=problems)

    return _ImportPlan(
        files=files,
        urls=urls,
        avatar=avatar,
        header_logo=header_logo,
        items_not_imported=sum(
            1
            for course in manifest.moodle_courses
            for item in course.items
            if not item.importable
        ),
    )


def _delete_row(session: Session, model: type[SQLModel], row_id: UUID) -> None:
    row = session.get(model, row_id)
    if row is not None:
        session.delete(row)
        session.commit()


def _delete_object(storage: StorageManager, storage_path: str) -> None:
    if not storage.delete_file(storage_path):
        raise ImportStorageError(f"Storage did not confirm deleting {storage_path}")


class _Undo:
    """Undo steps of the items an import created, run in reverse order."""

    def __init__(self, import_id: UUID, session: Session) -> None:
        self._import_id = import_id
        self._session = session
        self._steps: list[tuple[str, Callable[[], None]]] = []

    def add(self, description: str, step: Callable[[], None]) -> None:
        self._steps.append((description, step))

    def run(self) -> None:
        """Run every step; a failed step is logged and the next one runs."""
        self._session.rollback()
        for description, step in reversed(self._steps):
            try:
                step()
            except Exception as e:
                self._session.rollback()
                logger.error(
                    "Import undo step failed",
                    extra={
                        "import_id": str(self._import_id),
                        "step": description,
                        "error": str(e),
                    },
                )


def _create_file(
    session: Session,
    user: User,
    reader: _ArchiveReader,
    target: _FileTarget,
    file_pool: DataSource,
    storage: StorageManager,
    undo: _Undo,
) -> UUID:
    candidate = target.candidate
    file_id = uuid4()
    extension = file_upload_manager.file_extension(candidate.library_name)
    storage_path = get_library_file_path(
        user_id=user.id, file_id=file_id, extension=extension
    )
    with tempfile.NamedTemporaryFile() as temp_file:
        temp_file.write(reader.read(candidate.path))
        temp_file.flush()
        if not storage.upload_file(
            local_path=temp_file.name,
            storage_path=storage_path,
            content_type=candidate.mime_type,
        ):
            raise ImportStorageError(
                f"Failed to store {candidate.path} at {storage_path}"
            )
    undo.add(f"object {storage_path}", partial(_delete_object, storage, storage_path))
    UploadedFileRepository(session).create(
        {
            "id": file_id,
            "datasource_id": file_pool.id,
            "original_filename": candidate.library_name,
            "stored_filename": f"{file_id}{extension}",
            "file_size": candidate.size,
            "mime_type": candidate.mime_type,
            "file_hash": candidate.sha256,
            "storage_path": storage_path,
            "tags": json.dumps(candidate.tags),
            "is_free_text": candidate.is_free_text,
            "knowledge_only": target.knowledge_only,
            "status": FileStatus.UPLOADED,
        }
    )
    undo.add(
        f"uploaded file {file_id}", partial(_delete_row, session, UploadedFile, file_id)
    )
    return file_id


def _chatbot_fields(manifest: ArchiveManifest) -> ChatbotFields:
    chatbot = manifest.chatbot
    return ChatbotFields(
        name=chatbot.name,
        description=chatbot.description,
        persona_type=chatbot.persona_type,
        custom_persona=chatbot.custom_persona,
        # validate_chatbot_fields refused unknown language codes
        prompt_suggestions=dump_prompt_suggestions(
            {
                InterfaceLanguage(lang): items
                for lang, items in chatbot.prompt_suggestions.items()
            }
        ),
        opening_question=dump_opening_question(
            {InterfaceLanguage(lang): q for lang, q in chatbot.opening_question.items()}
        ),
        cite_sources=chatbot.cite_sources,
        force_ocr=chatbot.force_ocr,
        persist_session=chatbot.persist_session,
        pii_filter_enabled=chatbot.pii_filter_enabled,
        accent_color=chatbot.accent_color,
        header_color=chatbot.header_color,
    )


def _apply_schedule(
    session: Session, chatbot: Chatbot, schedule: ManifestReindexSchedule, undo: _Undo
) -> None:
    """Set the schedule columns as PUT /reindex-schedule does, and register it."""
    # validate_chatbot_fields refused incomplete schedules
    assert schedule.frequency is not None and schedule.hour is not None
    weekly = schedule.frequency == ReindexFrequency.WEEKLY
    day_of_week = schedule.day_of_week if weekly else None
    day_of_month = None if weekly else schedule.day_of_month
    ChatbotRepository(session).update_chatbot(
        chatbot_id=chatbot.id,
        chatbot_in={
            "reindex_schedule_enabled": True,
            "reindex_schedule_frequency": schedule.frequency,
            "reindex_schedule_day_of_week": day_of_week,
            "reindex_schedule_day_of_month": day_of_month,
            "reindex_schedule_hour": schedule.hour,
            "reindex_schedule_minute": schedule.minute,
        },
    )
    scheduler_service.schedule_chatbot_reindex(
        chatbot.id,
        frequency=schedule.frequency,
        hour=schedule.hour,
        minute=schedule.minute,
        day_of_week=day_of_week,
        day_of_month=day_of_month,
    )
    undo.add(
        f"schedule of chatbot {chatbot.id}",
        partial(scheduler_service.unschedule_chatbot_reindex, chatbot.id),
    )


def _create(
    session: Session,
    user: User,
    reader: _ArchiveReader,
    manifest: ArchiveManifest,
    plan: _ImportPlan,
    undo: _Undo,
) -> ImportCreated:
    library = LibraryService(session)
    storage = StorageManager()
    kb_repo = KnowledgeBaseRepository(session)

    file_ids: list[UUID] = []
    file_pool = library.get_or_create_file_pool(user) if plan.files else None
    for target in plan.files:
        if target.reused is not None:
            file_ids.append(target.reused.id)
        elif file_pool is not None:
            file_ids.append(
                _create_file(session, user, reader, target, file_pool, storage, undo)
            )

    url_pool = library.get_or_create_url_pool(user) if plan.urls else None
    new_urls = {
        t.url: LibraryUrl(
            datasource_id=url_pool.id,
            url=t.url,
            crawl_depth=t.crawl_depth,
            max_pages=t.max_pages,
        )
        for t in plan.urls
        if t.reused is None and url_pool is not None
    }
    session.add_all(new_urls.values())
    session.commit()
    for library_url in new_urls.values():
        undo.add(
            f"library url {library_url.id}",
            partial(_delete_row, session, LibraryUrl, library_url.id),
        )
    url_ids = [
        t.reused.id if t.reused is not None else new_urls[t.url].id for t in plan.urls
    ]

    chatbot_service = ChatbotService(session)
    chatbot = chatbot_service.create_chatbot_with_knowledge_base(
        user, _chatbot_fields(manifest)
    )
    undo.add(
        f"chatbot {chatbot.id}", partial(chatbot_service.delete_chatbot, chatbot, user)
    )

    branding = BrandingService(session)
    if plan.avatar is not None:
        avatar_path = branding.store_avatar(chatbot, plan.avatar)
        undo.add(f"object {avatar_path}", partial(_delete_object, storage, avatar_path))
    if plan.header_logo is not None:
        logo_path = branding.store_header_logo(chatbot, plan.header_logo)
        undo.add(f"object {logo_path}", partial(_delete_object, storage, logo_path))

    if file_pool is not None:
        kb_repo.add_datasource(
            knowledge_base_id=chatbot.knowledge_base_id,
            datasource_id=file_pool.id,
            selection=SelectionService.build_file_selections(
                list(dict.fromkeys(file_ids))
            ),
        )
    if url_pool is not None:
        kb_repo.add_datasource(
            knowledge_base_id=chatbot.knowledge_base_id,
            datasource_id=url_pool.id,
            selection=SelectionService.build_url_selections(url_ids),
        )

    schedule = manifest.chatbot.reindex_schedule
    if schedule is None:
        schedule_outcome = ImportScheduleOutcome.NONE
    elif url_ids:
        _apply_schedule(session, chatbot, schedule, undo)
        schedule_outcome = ImportScheduleOutcome.IMPORTED
    else:
        schedule_outcome = ImportScheduleOutcome.DROPPED_NO_URL_SOURCES

    # the knowledge_only merge, last and in one commit
    made_knowledge_only: list[str] = []
    for target in plan.files:
        reused = target.reused
        if reused is not None and target.knowledge_only and not reused.knowledge_only:
            reused.knowledge_only = True
            made_knowledge_only.append(reused.original_filename)
    session.commit()

    return ImportCreated(
        chatbot_id=chatbot.id,
        report=ChatbotImportReport(
            files_created=sum(1 for t in plan.files if t.reused is None),
            files_reused=[
                t.reused.original_filename for t in plan.files if t.reused is not None
            ],
            files_made_knowledge_only=made_knowledge_only,
            items_not_imported=plan.items_not_imported,
            urls_created=len(new_urls),
            urls_reused_with_other_settings=[
                UrlSettingsDifference(
                    url=t.url,
                    archive=UrlCrawlSettings(
                        crawl_depth=t.crawl_depth, max_pages=t.max_pages
                    ),
                    kept=UrlCrawlSettings(
                        crawl_depth=t.reused.crawl_depth, max_pages=t.reused.max_pages
                    ),
                )
                for t in plan.urls
                if t.reused is not None
                and (t.reused.crawl_depth, t.reused.max_pages)
                != (t.crawl_depth, t.max_pages)
            ],
            schedule=schedule_outcome,
            source_timezone_differs=(
                manifest.source_timezone != settings.SCHEDULER_TIMEZONE
            ),
            reindex_started=False,
            reindex_error=None,
        ),
    )


def import_archive(session: Session, archive: BinaryIO, user: User) -> ImportOutcome:
    """Import a chatbot archive as a new chatbot owned by ``user``.

    Returns ImportRejected, having written nothing, when the archive or any
    of its items is refused. Any error while creating undoes everything the
    import created, then re-raises. Pools the import created are kept.
    """
    import_id = uuid4()
    try:
        reader, manifest = _open_archive(archive)
        plan = _plan_import(session, user, reader, manifest)
    except _ArchiveRejected as e:
        return ImportRejected(problems=[e.problem])
    if isinstance(plan, ImportRejected):
        return plan

    undo = _Undo(import_id, session)
    try:
        created = _create(session, user, reader, manifest, plan, undo)
    except Exception:
        logger.error(
            "Chatbot import failed, undoing what it created",
            extra={"import_id": str(import_id), "user_id": str(user.id)},
            exc_info=True,
        )
        undo.run()
        raise
    logger.info(
        "Imported chatbot archive",
        extra={
            "import_id": str(import_id),
            "user_id": str(user.id),
            "chatbot_id": str(created.chatbot_id),
            "files_created": created.report.files_created,
        },
    )
    return created
