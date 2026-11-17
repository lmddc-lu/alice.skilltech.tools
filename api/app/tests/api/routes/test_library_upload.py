"""Tests for the library file type, size and storage limit rules on upload.

A refused file is reported in ``failed`` with its English reason, and the
rest of the batch still uploads.
"""

import io
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, UploadFile
from sqlmodel import Session

from app.api_v2.routes.library.files import (
    create_library_text_entry,
    upload_library_files,
)
from app.api_v2.routes.library.schemas import LibraryTextEntryCreate
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.storage import StorageManager
from app.models.tables import User
from app.services.file_upload_service import LIBRARY_MAX_FILE_BYTES
from app.tests.supervised_factories import make_request


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


async def test_unsupported_and_oversized_files_are_refused(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(StorageManager, "upload_file", MagicMock(return_value=True))
    files = [
        UploadFile(file=io.BytesIO(b"MZ"), filename="tool.exe"),
        UploadFile(
            file=io.BytesIO(b"%PDF"),
            filename="huge.pdf",
            size=LIBRARY_MAX_FILE_BYTES + 1,
        ),
        UploadFile(file=io.BytesIO(b"%PDF"), filename="syllabus.pdf"),
    ]

    response = await upload_library_files(
        make_request("POST", {}, {}), db, test_user, files
    )

    assert [f.filename for f in response.uploaded] == ["syllabus.pdf"]
    assert {(f.filename, f.error) for f in response.failed} == {
        ("tool.exe", "Unsupported file type: .exe"),
        ("huge.pdf", "File size exceeds 100MB limit"),
    }


async def test_uploads_past_the_storage_limit_are_refused(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(StorageManager, "upload_file", MagicMock(return_value=True))
    monkeypatch.setattr(settings, "LIBRARY_STORAGE_LIMIT_BYTES", 10)
    files = [
        UploadFile(file=io.BytesIO(b"%PDF-1"), filename="first.pdf"),
        UploadFile(file=io.BytesIO(b"%PDF-2"), filename="second.pdf"),
    ]

    response = await upload_library_files(
        make_request("POST", {}, {}), db, test_user, files
    )

    assert [f.filename for f in response.uploaded] == ["first.pdf"]
    assert [(f.filename, f.error_code) for f in response.failed] == [
        ("second.pdf", "storage_limit_reached")
    ]

    with pytest.raises(HTTPException) as exc_info:
        await create_library_text_entry(
            LibraryTextEntryCreate(title="notes", content="12345"), db, test_user
        )
    assert exc_info.value.status_code == 409
    assert isinstance(exc_info.value.detail, dict)
    assert exc_info.value.detail["error_code"] == "storage_limit_reached"
