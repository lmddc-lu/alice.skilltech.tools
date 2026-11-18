"""Dashboard order of the user's chatbots.

- ``PUT /chatbots/order``: save the order
"""

from fastapi import HTTPException

from app.api_v2.deps import SessionDep, UserDep
from app.repositories.chatbot import ChatbotRepository

from .router import router
from .schemas import ChatbotOrderUpdate


@router.put("/chatbots/order", status_code=204)
def set_chatbot_order(
    body: ChatbotOrderUpdate,
    session: SessionDep,
    user: UserDep,
) -> None:
    """Save the order the user's chatbots are listed in.

    ``chatbot_ids`` must list every chatbot of the user exactly once. A list
    built before a chatbot was created or deleted elsewhere is refused with
    409, so no chatbot is left without a place.
    """
    requested_ids = set(body.chatbot_ids)
    if len(requested_ids) != len(body.chatbot_ids):
        raise HTTPException(
            status_code=400,
            detail="chatbot_ids lists the same chatbot more than once",
        )
    repo = ChatbotRepository(session)
    owned_ids = repo.get_ids_by_owner(user.id)
    if requested_ids != owned_ids:
        raise HTTPException(
            status_code=409,
            detail=(
                f"chatbot_ids must list each of your {len(owned_ids)} chatbots "
                f"once: {len(requested_ids - owned_ids)} unknown, "
                f"{len(owned_ids - requested_ids)} missing"
            ),
        )
    repo.set_order(user.id, body.chatbot_ids)
