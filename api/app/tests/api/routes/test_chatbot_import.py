"""Tests for importing a chatbot archive.

Import is all-or-nothing: an archive refused by a gate or with any invalid
item writes nothing, and a failure while creating undoes every row and
object created. The checked-in golden archive, built by the worker from the
chatbot_archive_v2 fixture, must import. Re-importing reuses files and URLs.
"""

import io
import json
import struct
import warnings
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

import app.api_v2.routes.chatbots.archive as archive_routes
import app.services.chatbot_import_service as import_service
from app.api_v2.routes.chatbots.archive import import_chatbot_archive
from app.api_v2.routes.chatbots.schemas import ChatbotImportResponse
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.storage import StorageManager
from app.models.enums import ChatbotAccessLevel, ImportScheduleOutcome
from app.models.tables import (
    Chatbot,
    KnowledgeBase,
    KnowledgeBaseDatasourceLink,
    LibraryUrl,
    UploadedFile,
    User,
)
from app.repositories.chatbot import ChatbotRepository
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.services import knowledgebase_service
from app.services.indexing_service import IndexingService
from app.services.scheduler_service import scheduler_service
from app.services.selection_service import SelectionService
from app.tests.supervised_factories import make_request

GOLDEN_ARCHIVE = (
    Path(__file__).resolve().parents[2]
    / "fixtures"
    / "chatbot_archive_v2"
    / "archive.zip"
)
GOLDEN_FILE_NAMES = {
    "syllabus.pdf",
    "Course notes.txt",
    "Biology 2027 - Lab 2 - protocol.pdf",
    "Biology 2027 - Glossary - Osmosis.html",
    "Biology 2027 - Week 1.html",
}
GOLDEN_URL = "https://example.org/osmosis"


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


@pytest.fixture
def services(
    monkeypatch: pytest.MonkeyPatch, test_engine: Engine
) -> Iterator[SimpleNamespace]:
    """Stand-ins for storage, DNS, the scheduler, the vector index and the
    reindex. The import's own session uses the test database."""
    monkeypatch.setattr(archive_routes, "engine", test_engine)
    upload = MagicMock(return_value=True)
    delete = MagicMock(return_value=True)
    monkeypatch.setattr(StorageManager, "upload_file", upload)
    monkeypatch.setattr(StorageManager, "delete_file", delete)
    schedule = MagicMock()
    monkeypatch.setattr(scheduler_service, "schedule_chatbot_reindex", schedule)
    monkeypatch.setattr(
        knowledgebase_service,
        "delete_knowledge_by_local_id",
        MagicMock(return_value=True),
    )
    reindex = AsyncMock(return_value=(True, None))
    monkeypatch.setattr(IndexingService, "trigger_reindex_safe", reindex)
    public_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]
    with patch("socket.getaddrinfo", return_value=public_dns):
        yield SimpleNamespace(
            upload=upload, delete=delete, schedule=schedule, reindex=reindex
        )


def _golden_members() -> dict[str, bytes]:
    with zipfile.ZipFile(GOLDEN_ARCHIVE) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def _archive(
    change: Callable[[dict[str, Any]], None], extra: dict[str, bytes]
) -> bytes:
    """The golden archive with its manifest changed and members added."""
    members = _golden_members()
    manifest = json.loads(members["manifest.json"])
    change(manifest)
    members["manifest.json"] = json.dumps(manifest).encode()
    members.update(extra)
    return _zip(members)


async def _import(db: Session, user: User, data: bytes) -> ChatbotImportResponse:
    response: ChatbotImportResponse = await import_chatbot_archive(
        make_request("POST", {}, {}),
        UploadFile(file=io.BytesIO(data), filename="archive.zip"),
        db,
        user,
    )
    return response


async def _rejection(db: Session, user: User, data: bytes) -> HTTPException:
    with pytest.raises(HTTPException) as exc_info:
        await _import(db, user, data)
    return exc_info.value


def _problems(error: HTTPException) -> list[dict[str, Any]]:
    assert error.status_code == 422
    assert isinstance(error.detail, dict)
    problems: list[dict[str, Any]] = error.detail["problems"]
    return problems


def _assert_nothing_written(db: Session, services: SimpleNamespace) -> None:
    db.expire_all()
    assert db.exec(select(Chatbot)).all() == []
    assert db.exec(select(KnowledgeBase)).all() == []
    assert db.exec(select(UploadedFile)).all() == []
    assert db.exec(select(LibraryUrl)).all() == []
    services.upload.assert_not_called()


async def test_golden_archive_creates_the_chatbot(
    db: Session, test_user: User, services: SimpleNamespace
) -> None:
    response = await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    report = response.report
    assert report.files_created == 5
    assert report.files_reused == []
    assert report.items_not_imported == 2
    assert report.urls_created == 1
    assert report.schedule == ImportScheduleOutcome.IMPORTED
    assert report.source_timezone_differs is False
    assert report.reindex_started is True

    chatbot = db.get(Chatbot, response.chatbot_id)
    assert chatbot is not None
    assert chatbot.owner_id == test_user.id
    assert chatbot.access_level == ChatbotAccessLevel.PRIVATE
    assert chatbot.api_enabled is False
    assert (chatbot.name, chatbot.description) == ("Biology helper", "Week 1-6")
    assert chatbot.persona_type == "teacher"
    assert json.loads(chatbot.prompt_suggestions or "{}") == {
        "en": ["What is osmosis?"],
        "fr": ["Qu'est-ce que l'osmose ?"],
    }
    assert json.loads(chatbot.opening_question or "{}") == {
        "en": "Which chapter are you working on?"
    }
    assert chatbot.accent_color == "#1a73e8"
    assert chatbot.header_color == "#0b1f3a"
    assert chatbot.cite_sources is True
    assert chatbot.avatar_storage_path is not None
    assert chatbot.header_logo_storage_path is None
    assert chatbot.reindex_schedule_enabled is True
    assert (chatbot.reindex_schedule_frequency, chatbot.reindex_schedule_hour) == (
        "weekly",
        6,
    )
    services.schedule.assert_called_once_with(
        chatbot.id,
        frequency="weekly",
        hour=6,
        minute=0,
        day_of_week=0,
        day_of_month=None,
    )

    files = db.exec(select(UploadedFile)).all()
    assert {f.original_filename for f in files} == GOLDEN_FILE_NAMES
    notes = next(f for f in files if f.original_filename == "Course notes.txt")
    assert (notes.is_free_text, notes.knowledge_only) == (True, True)
    week = next(f for f in files if f.original_filename == "Biology 2027 - Week 1.html")
    assert json.loads(week.tags or "[]") == ["import", "Biology 2027"]
    # five library files and the avatar
    assert services.upload.call_count == 6

    links = db.exec(
        select(KnowledgeBaseDatasourceLink).where(
            KnowledgeBaseDatasourceLink.knowledge_base_id == chatbot.knowledge_base_id
        )
    ).all()
    selections = [SelectionService.parse_selections(link.selection) for link in links]
    assert sorted(len(s) for s in selections) == [1, 5]
    assert [u.url for u in db.exec(select(LibraryUrl)).all()] == [GOLDEN_URL]
    services.reindex.assert_awaited_once()


def _with_member_sizes(data: bytes, member: str, size: int) -> bytes:
    """The archive with the central directory sizes of member set to size."""
    name = member.encode()
    index = data.index(b"PK\x01\x02")
    while data[index + 46 : index + 46 + _name_length(data, index)] != name:
        index = data.index(b"PK\x01\x02", index + 4)
    patched = bytearray(data)
    # compressed and uncompressed sizes of the central directory header
    patched[index + 20 : index + 28] = struct.pack("<II", size, size)
    return bytes(patched)


def _name_length(data: bytes, header: int) -> int:
    length: int = struct.unpack("<H", data[header + 28 : header + 30])[0]
    return length


def _symlink_archive() -> bytes:
    members = _golden_members()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        link = zipfile.ZipInfo("files/link")
        link.external_attr = 0o120777 << 16
        zf.writestr(link, "/etc/passwd")
    return buffer.getvalue()


def _duplicate_archive() -> bytes:
    members = _golden_members()
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(buffer, "w") as zf:
            for name, data in members.items():
                zf.writestr(name, data)
            zf.writestr("files/syllabus.pdf", b"other")
    return buffer.getvalue()


def _set(key: str, value: object) -> Callable[[dict[str, Any]], None]:
    def change(manifest: dict[str, Any]) -> None:
        manifest[key] = value

    return change


@pytest.mark.parametrize(
    ("build", "reason"),
    [
        (lambda: b"not a zip", "not_a_zip"),
        (
            lambda: _with_member_sizes(
                GOLDEN_ARCHIVE.read_bytes(), "files/syllabus.pdf", 5
            ),
            "not_a_zip",
        ),
        (lambda: _archive(lambda m: None, {"/etc/cron.d/x": b"x"}), "unsafe_path"),
        (lambda: _archive(lambda m: None, {"files/../../x": b"x"}), "unsafe_path"),
        (_symlink_archive, "unsafe_path"),
        (_duplicate_archive, "duplicate_entry"),
        (
            lambda: _zip(
                {k: v for k, v in _golden_members().items() if k != "manifest.json"}
            ),
            "missing_manifest",
        ),
        (lambda: _archive(_set("files", "nope"), {}), "invalid_manifest"),
        (lambda: _archive(_set("format", "other-archive"), {}), "unsupported_format"),
    ],
)
async def test_archive_gates_refuse_with_one_problem(
    db: Session,
    test_user: User,
    services: SimpleNamespace,
    build: Callable[[], bytes],
    reason: str,
) -> None:
    error = await _rejection(db, test_user, build())

    [problem] = _problems(error)
    assert problem["reason"] == reason
    _assert_nothing_written(db, services)


async def test_newer_schema_version_names_both_versions(
    db: Session, test_user: User, services: SimpleNamespace
) -> None:
    error = await _rejection(db, test_user, _archive(_set("schema_version", 3), {}))

    [problem] = _problems(error)
    assert problem["reason"] == "newer_schema_version"
    assert "version 3" in problem["detail"]
    assert "version 2" in problem["detail"]
    _assert_nothing_written(db, services)


@pytest.mark.parametrize(
    ("limit", "value", "reason"),
    [
        ("IMPORT_MAX_ENTRIES", 3, "too_many_entries"),
        ("IMPORT_MAX_UNPACKED_BYTES", 100, "unpacked_too_large"),
    ],
)
async def test_archive_limits(
    db: Session,
    test_user: User,
    services: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
    value: int,
    reason: str,
) -> None:
    monkeypatch.setattr(import_service, limit, value)

    error = await _rejection(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    [problem] = _problems(error)
    assert problem["reason"] == reason
    _assert_nothing_written(db, services)


async def test_archive_over_the_cap_is_413(
    db: Session,
    test_user: User,
    services: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(archive_routes, "IMPORT_MAX_ARCHIVE_BYTES", 10)
    data = GOLDEN_ARCHIVE.read_bytes()

    error = await _rejection(db, test_user, data)

    assert error.status_code == 413
    # FastAPI carries any JSON value in detail, typed str by Starlette
    detail: object = error.detail
    assert detail == {
        "code": "archive_too_large",
        "size_bytes": len(data),
        "limit_bytes": 10,
    }
    _assert_nothing_written(db, services)


async def test_every_item_problem_is_listed(
    db: Session, test_user: User, services: SimpleNamespace
) -> None:
    def change(manifest: dict[str, Any]) -> None:
        manifest["files"].append(
            {
                "path": "files/tool.exe",
                "original_filename": "tool.exe",
                "size": 2,
                "sha256": "x",
                "mime_type": "application/octet-stream",
                "is_free_text": False,
                "knowledge_only": False,
            }
        )
        manifest["urls"].append(
            {"url": "http://example.org/plain", "crawl_depth": 0, "max_pages": 1}
        )
        manifest["chatbot"]["reindex_schedule"]["hour"] = 25
        manifest["chatbot"]["custom_persona"] = "x" * 40_001

    data = _archive(change, {"files/tool.exe": b"MZ", "chatbot/avatar.png": b"<svg/>"})

    error = await _rejection(db, test_user, data)

    assert {p["item"]: p["reason"] for p in _problems(error)} == {
        "files/tool.exe": "unsupported_type",
        "http://example.org/plain": "invalid_url",
        "chatbot.reindex_schedule": "invalid_field",
        "chatbot.custom_persona": "invalid_field",
        "chatbot/avatar.png": "invalid_image",
    }
    _assert_nothing_written(db, services)


async def test_files_past_the_storage_limit_refuse_the_import(
    db: Session,
    test_user: User,
    services: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "LIBRARY_STORAGE_LIMIT_BYTES", 10)

    error = await _rejection(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    assert [(p["item"], p["reason"]) for p in _problems(error)] == [
        ("files", "storage_limit_exceeded")
    ]
    _assert_nothing_written(db, services)


def _stored_keys(services: SimpleNamespace) -> set[str]:
    return {c.kwargs["storage_path"] for c in services.upload.call_args_list}


def _deleted_keys(services: SimpleNamespace) -> set[str]:
    return {c.args[0] for c in services.delete.call_args_list}


async def test_failure_after_branding_undoes_everything(
    db: Session,
    test_user: User,
    services: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        KnowledgeBaseRepository,
        "add_datasource",
        MagicMock(side_effect=RuntimeError("link failed")),
    )

    with pytest.raises(RuntimeError, match="link failed"):
        await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    db.expire_all()
    assert db.exec(select(Chatbot)).all() == []
    assert db.exec(select(KnowledgeBase)).all() == []
    assert db.exec(select(UploadedFile)).all() == []
    assert db.exec(select(LibraryUrl)).all() == []
    # the five library files and the avatar
    assert len(_stored_keys(services)) == 6
    assert _stored_keys(services) <= _deleted_keys(services)


async def test_failure_before_the_chatbot_undoes_everything(
    db: Session,
    test_user: User,
    services: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ChatbotRepository,
        "create_chatbot",
        MagicMock(side_effect=RuntimeError("insert failed")),
    )

    with pytest.raises(RuntimeError, match="insert failed"):
        await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    db.expire_all()
    assert db.exec(select(KnowledgeBase)).all() == []
    assert db.exec(select(UploadedFile)).all() == []
    assert db.exec(select(LibraryUrl)).all() == []
    assert _stored_keys(services) == _deleted_keys(services)


@pytest.mark.usefixtures("services")
async def test_reimport_reuses_files_and_urls(db: Session, test_user: User) -> None:
    await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    second = await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    assert second.report.files_created == 0
    assert set(second.report.files_reused) == GOLDEN_FILE_NAMES
    assert second.report.urls_created == 0
    assert second.report.urls_reused_with_other_settings == []
    assert len(db.exec(select(UploadedFile)).all()) == 5
    assert len(db.exec(select(Chatbot)).all()) == 2


@pytest.mark.usefixtures("services")
async def test_duplicates_inside_the_archive_collapse(
    db: Session, test_user: User
) -> None:
    syllabus = _golden_members()["files/syllabus.pdf"]

    def change(manifest: dict[str, Any]) -> None:
        copy = dict(manifest["files"][0])
        copy.update(path="files/copy.pdf", original_filename="copy.pdf")
        manifest["files"].append(copy)

    response = await _import(
        db, test_user, _archive(change, {"files/copy.pdf": syllabus})
    )

    assert response.report.files_created == 5
    names = {f.original_filename for f in db.exec(select(UploadedFile)).all()}
    assert "copy.pdf" not in names


@pytest.mark.usefixtures("services")
async def test_knowledge_only_merges_to_the_safer_flag(
    db: Session, test_user: User
) -> None:
    await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    def change(manifest: dict[str, Any]) -> None:
        # syllabus citable in the library, knowledge only in the archive;
        # the notes the other way round
        manifest["files"][0]["knowledge_only"] = True
        manifest["files"][1]["knowledge_only"] = False

    response = await _import(db, test_user, _archive(change, {}))

    assert response.report.files_made_knowledge_only == ["syllabus.pdf"]
    files = {f.original_filename: f for f in db.exec(select(UploadedFile)).all()}
    assert files["syllabus.pdf"].knowledge_only is True
    assert files["Course notes.txt"].knowledge_only is True


@pytest.mark.usefixtures("services")
async def test_existing_url_keeps_its_settings(db: Session, test_user: User) -> None:
    await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())
    library_url = db.exec(select(LibraryUrl)).one()
    library_url.crawl_depth = 2
    library_url.max_pages = 20
    db.commit()

    response = await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    [difference] = response.report.urls_reused_with_other_settings
    assert difference.url == GOLDEN_URL
    assert (difference.archive.crawl_depth, difference.archive.max_pages) == (1, 10)
    assert (difference.kept.crawl_depth, difference.kept.max_pages) == (2, 20)
    db.refresh(library_url)
    assert (library_url.crawl_depth, library_url.max_pages) == (2, 20)


@pytest.mark.usefixtures("services")
async def test_archive_with_web_pages_is_refused_when_they_are_turned_off(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "URL_SOURCES_ENABLED", False)

    error = await _rejection(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    assert [(p["item"], p["reason"]) for p in _problems(error)] == [
        ("urls", "urls_disabled")
    ]
    assert db.exec(select(Chatbot)).all() == []


async def test_schedule_is_dropped_without_url_sources(
    db: Session, test_user: User, services: SimpleNamespace
) -> None:
    response = await _import(db, test_user, _archive(_set("urls", []), {}))

    assert response.report.schedule == ImportScheduleOutcome.DROPPED_NO_URL_SOURCES
    services.schedule.assert_not_called()
    chatbot = db.get(Chatbot, response.chatbot_id)
    assert chatbot is not None
    assert chatbot.reindex_schedule_enabled is False


async def test_reindex_failure_still_creates_the_chatbot(
    db: Session, test_user: User, services: SimpleNamespace
) -> None:
    services.reindex.return_value = (False, "broker down")

    response = await _import(db, test_user, GOLDEN_ARCHIVE.read_bytes())

    assert response.report.reindex_started is False
    assert response.report.reindex_error == "broker down"
    assert db.get(Chatbot, response.chatbot_id) is not None
