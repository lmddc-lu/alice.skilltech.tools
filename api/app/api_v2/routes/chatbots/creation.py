"""Chatbot creation endpoint.

Creates the chatbot with its (empty) knowledge base only. Data sources
are linked afterwards from the user's library via the sources endpoints.
"""

from fastapi import Request

from app.api_v2.deps import ChatbotServiceDep, UserDep
from app.core.rate_limit import limiter
from app.models.schemas import DetailedChatbotResponse
from app.models.tables import ChatbotFields
from app.services.chatbot_service import dump_opening_question, dump_prompt_suggestions

from .router import router
from .schemas import ChatbotCreate


@router.post("/chatbots")
@limiter.limit("10/minute")
def create_chatbot(
    request: Request,
    body: ChatbotCreate,
    user: UserDep = None,  # type: ignore[assignment]
    chatbot_service: ChatbotServiceDep = None,  # type: ignore[assignment]
) -> DetailedChatbotResponse:
    """Create a chatbot with an empty knowledge base."""
    chatbot = chatbot_service.create_chatbot_with_knowledge_base(
        user,
        ChatbotFields(
            name=body.name,
            description=body.description,
            persona_type=body.persona_type,
            custom_persona=body.custom_persona,
            prompt_suggestions=(
                dump_prompt_suggestions(body.prompt_suggestions)
                if body.prompt_suggestions is not None
                else None
            ),
            opening_question=(
                dump_opening_question(body.opening_question)
                if body.opening_question is not None
                else None
            ),
            cite_sources=body.cite_sources,
        ),
    )
    return chatbot_service.build_detailed_response(chatbot)
