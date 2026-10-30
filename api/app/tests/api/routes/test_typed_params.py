"""Malformed ids and enum filters are rejected by FastAPI with a 422.

Path ids and query filters are typed (``UUID``, ``JobStatus``), so a bad
value never reaches a handler and cannot surface as a 500.
"""

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.api_v2.deps import get_current_user, get_db
from app.core.config import settings
from app.main import fastapi_app
from app.models.tables import User


@pytest.fixture
def client(db: Session, admin_user: User) -> Generator[TestClient]:
    fastapi_app.dependency_overrides[get_db] = lambda: db
    fastapi_app.dependency_overrides[get_current_user] = lambda: admin_user
    yield TestClient(fastapi_app)
    fastapi_app.dependency_overrides.clear()


def test_malformed_chatbot_id_is_a_422(client: TestClient) -> None:
    response = client.get(f"{settings.API_V2_STR}/chatbots/not-a-uuid/files")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "chatbot_id"]


def test_invalid_job_status_filter_is_a_422(client: TestClient) -> None:
    response = client.get(
        f"{settings.API_V2_STR}/admin/monitoring/jobs", params={"status": "done"}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "status"]
