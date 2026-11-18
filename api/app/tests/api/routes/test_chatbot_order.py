"""Tests for the dashboard order of chatbots.

New chatbots come first, a saved order is how ``GET /chatbots`` lists them,
and an order that does not list exactly the user's chatbots is refused.
"""

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api_v2.routes.chatbots.listing import get_chatbots
from app.api_v2.routes.chatbots.ordering import set_chatbot_order
from app.api_v2.routes.chatbots.schemas import ChatbotOrderUpdate
from app.models.tables import ChatbotFields, User
from app.services.chatbot_service import ChatbotService
from app.tests.supervised_factories import make_chatbot


def _create(db: Session, owner: User, name: str) -> str:
    chatbot = ChatbotService(db).create_chatbot_with_knowledge_base(
        owner, ChatbotFields(name=name)
    )
    return str(chatbot.id)


def _listed_names(db: Session, user: User) -> list[str]:
    return [chatbot.name for chatbot in get_chatbots(db, user, skip=0, limit=100)]


def test_saved_order_is_the_listing_order(db: Session, test_user: User) -> None:
    ids = {name: _create(db, test_user, name) for name in ["A", "B", "C"]}
    assert _listed_names(db, test_user) == ["C", "B", "A"]
    updated_at = {
        c.id: c.updated_at for c in get_chatbots(db, test_user, skip=0, limit=100)
    }

    set_chatbot_order(
        ChatbotOrderUpdate.model_validate(
            {"chatbot_ids": [ids["B"], ids["A"], ids["C"]]}
        ),
        db,
        test_user,
    )

    assert _listed_names(db, test_user) == ["B", "A", "C"]
    # reordering is not an edit of the chatbots
    assert {
        c.id: c.updated_at for c in get_chatbots(db, test_user, skip=0, limit=100)
    } == updated_at

    _create(db, test_user, "D")
    assert _listed_names(db, test_user) == ["D", "B", "A", "C"]


def test_order_must_list_exactly_the_users_chatbots(
    db: Session, test_user: User, admin_user: User
) -> None:
    first = _create(db, test_user, "A")
    second = _create(db, test_user, "B")
    other_owner = str(make_chatbot(db, admin_user).id)

    for chatbot_ids, status in [
        ([first], 409),
        ([first, second, other_owner], 409),
        ([first, second, first], 400),
    ]:
        with pytest.raises(HTTPException) as error:
            set_chatbot_order(
                ChatbotOrderUpdate.model_validate({"chatbot_ids": chatbot_ids}),
                db,
                test_user,
            )
        assert error.value.status_code == status

    assert _listed_names(db, test_user) == ["B", "A"]
