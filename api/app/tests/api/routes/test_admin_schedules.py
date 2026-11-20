"""Admins see which scheduled chatbots nobody uses and can turn the schedule off."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.admin.schedules import disable_schedule, get_scheduled_chatbots
from app.models.enums import ReindexFrequency
from app.models.tables import Chatbot, User
from app.tests.supervised_factories import make_chatbot


def _scheduled_chatbot(
    db: Session, owner: User, name: str, last_chat_at: datetime | None
) -> Chatbot:
    chatbot = make_chatbot(db, owner)
    chatbot.name = name
    chatbot.reindex_schedule_enabled = True
    chatbot.reindex_schedule_frequency = ReindexFrequency.WEEKLY.value
    chatbot.reindex_schedule_day_of_week = 0
    chatbot.reindex_schedule_hour = 3
    chatbot.last_chat_request_at = last_chat_at
    db.commit()
    db.refresh(chatbot)
    return chatbot


def test_inactive_scheduled_chatbots_are_flagged_first(
    db: Session, test_user: User, admin_user: User
) -> None:
    now = datetime.now(UTC)
    _scheduled_chatbot(db, test_user, "Used", now - timedelta(days=2))
    _scheduled_chatbot(db, test_user, "Old chat", now - timedelta(days=60))
    _scheduled_chatbot(db, test_user, "Never", None)
    make_chatbot(db, test_user)  # no schedule: not listed

    result = get_scheduled_chatbots(db, admin_user, inactive_days=30)

    assert [(r.chatbot.name, r.inactive) for r in result.rows] == [
        ("Never", True),
        ("Old chat", True),
        ("Used", False),
    ]
    assert result.rows[0].owner.email == test_user.email
    assert result.rows[0].schedule.frequency == ReindexFrequency.WEEKLY


def test_admin_disables_another_users_schedule(
    db: Session, test_user: User, admin_user: User
) -> None:
    chatbot = _scheduled_chatbot(db, test_user, "Never", None)

    disable_schedule(chatbot.id, db, admin_user)

    db.refresh(chatbot)
    assert chatbot.reindex_schedule_enabled is False
    assert get_scheduled_chatbots(db, admin_user, inactive_days=30).rows == []


def test_disable_unknown_chatbot_is_404(db: Session, admin_user: User) -> None:
    with pytest.raises(HTTPException) as exc:
        disable_schedule(uuid4(), db, admin_user)
    assert exc.value.status_code == 404
