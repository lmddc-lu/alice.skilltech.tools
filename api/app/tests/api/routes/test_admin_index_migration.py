"""Tests for ``GET /admin/index/status`` and ``POST /admin/index/migrate``.

Migrating a KB is a forced reindex as its owner. KBs already on the desired
config, or with a job in flight (the trigger would cancel it), are skipped.
"""

from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlmodel import Session

from app.api_v2.routes.admin.index_migration import get_index_status, migrate_index
from app.api_v2.routes.admin.schemas import IndexMigrationRequest
from app.models.enums import IndexMigrationOutcome, IndexState, JobStatus, JobType
from app.models.tables import Chatbot, Job, User
from app.services.index_manifest import desired_manifest
from app.services.indexing_service import IndexingService
from app.tests.supervised_factories import make_chatbot


@pytest.fixture
def reindex(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    trigger = AsyncMock(return_value=(True, None))
    monkeypatch.setattr(IndexingService, "trigger_reindex_safe", trigger)
    return trigger


def _chatbot_with_manifest(
    db: Session, owner: User, manifest_json: str | None
) -> Chatbot:
    chatbot = make_chatbot(db, owner)
    chatbot.knowledge_base.index_manifest = manifest_json
    db.commit()
    return chatbot


async def test_migrate_starts_outdated_and_skips_the_rest(
    db: Session, test_user: User, admin_user: User, reindex: AsyncMock
) -> None:
    desired = desired_manifest()
    outdated_manifest = replace(
        desired, chunker_max_tokens=desired.chunker_max_tokens + 1
    )
    current = _chatbot_with_manifest(db, test_user, desired.to_json())
    outdated = _chatbot_with_manifest(db, test_user, outdated_manifest.to_json())
    outdated.force_ocr = True
    busy = _chatbot_with_manifest(db, test_user, outdated_manifest.to_json())
    db.add(
        Job(
            job_type=JobType.INGESTION,
            status=JobStatus.RUNNING,
            user_id=test_user.id,
            knowledge_base_id=busy.knowledge_base_id,
        )
    )
    db.commit()
    missing_id = uuid4()

    response = await migrate_index(
        IndexMigrationRequest(
            knowledge_base_ids=[
                current.knowledge_base_id,
                outdated.knowledge_base_id,
                busy.knowledge_base_id,
                missing_id,
            ]
        ),
        db,
        admin_user,
    )

    outcomes = {r.knowledge_base_id: r.outcome for r in response.results}
    assert outcomes == {
        current.knowledge_base_id: IndexMigrationOutcome.ALREADY_CURRENT,
        outdated.knowledge_base_id: IndexMigrationOutcome.STARTED,
        busy.knowledge_base_id: IndexMigrationOutcome.JOB_ACTIVE,
        missing_id: IndexMigrationOutcome.NOT_FOUND,
    }
    reindex.assert_awaited_once()
    call = reindex.await_args
    assert call is not None
    _session, kb_id, user = call.args
    assert kb_id == outdated.knowledge_base_id
    assert user.id == test_user.id
    assert call.kwargs == {"force": True, "force_ocr": True}


async def test_migrate_reports_a_failed_trigger(
    db: Session, test_user: User, admin_user: User, reindex: AsyncMock
) -> None:
    reindex.return_value = (False, "broker unreachable")
    unknown = _chatbot_with_manifest(db, test_user, None)

    response = await migrate_index(
        IndexMigrationRequest(knowledge_base_ids=[unknown.knowledge_base_id]),
        db,
        admin_user,
    )

    [result] = response.results
    assert result.outcome == IndexMigrationOutcome.FAILED
    assert result.error == "broker unreachable"


def test_status_classifies_every_kb(
    db: Session, test_user: User, admin_user: User
) -> None:
    desired = desired_manifest()
    stale_manifest = replace(desired, embedding_dim=desired.embedding_dim + 1)
    current = _chatbot_with_manifest(db, test_user, desired.to_json())
    stale = _chatbot_with_manifest(db, test_user, stale_manifest.to_json())
    unknown = _chatbot_with_manifest(db, test_user, None)

    status = get_index_status(db, admin_user)

    states = {row.knowledge_base_id: row.state for row in status.rows}
    assert states == {
        current.knowledge_base_id: IndexState.CURRENT,
        stale.knowledge_base_id: IndexState.STALE,
        unknown.knowledge_base_id: IndexState.UNKNOWN,
    }
    assert status.counts[IndexState.OUTDATED] == 0
    stale_row = next(
        r for r in status.rows if r.knowledge_base_id == stale.knowledge_base_id
    )
    assert stale_row.chatbots[0].name == stale.name
    assert stale_row.built is not None
    assert stale_row.built.embedding_dim == desired.embedding_dim + 1
