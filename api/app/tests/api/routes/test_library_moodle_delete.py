"""Tests for deleting a library Moodle connection.

Storage is cleared first: when it fails the route returns 500 and the
connection row stays, so a retry can finish the job.
"""

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.library.moodle import delete_moodle_connection
from app.core.storage import StorageManager
from app.models.enums import SourceType
from app.models.tables import DataSource, User
from app.services.datasource_service import DatasourceService


async def test_storage_failure_returns_500_and_keeps_the_connection(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    datasource = DataSource(
        name="Test Moodle", source_type=SourceType.MOODLE, owner_id=test_user.id
    )
    db.add(datasource)
    db.commit()
    monkeypatch.setattr(
        StorageManager,
        "delete_connection_files",
        lambda self, user_id, datasource_id: (0, ["Failed to delete a.pdf: boom"]),
    )

    with pytest.raises(HTTPException) as exc_info:
        await delete_moodle_connection(
            datasource.id, db, test_user, DatasourceService(db)
        )

    assert exc_info.value.status_code == 500
    assert "Failed to delete a.pdf: boom" in exc_info.value.detail
    assert db.get(DataSource, datasource.id) is not None
