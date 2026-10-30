"""Read-only listing and access-gate endpoints for chatbots.

- ``GET  /chatbots``: owner's chatbot list
- ``GET  /chatbots/{id}/details``: owner-only detailed view
- ``GET  /chatbots/{id}/info``: public access-requirements probe
- ``POST /chatbots/{id}/access``: verify access and return public view
"""

from uuid import UUID

from fastapi import HTTPException
from sqlmodel import Session, col, select

from app.api_v2.deps import (
    ChatbotServiceDep,
    OptionalUserDep,
    SessionDep,
    UserDep,
)
from app.core.storage import build_chatbot_avatar_url
from app.models.enums import (
    ChatbotAccessLevel,
    ChatbotPersonaType,
    KnowledgeBaseStatus,
    SourceType,
)
from app.models.schemas import (
    ChatbotInfoResponse,
    ChatbotResponse,
    DetailedChatbotResponse,
    PublicChatbotResponse,
)
from app.models.tables import DataSource, KnowledgeBaseDatasourceLink
from app.repositories.chatbot import ChatbotRepository
from app.services.access_service import AccessService
from app.services.chatbot_service import (
    build_chatbot_branding,
    parse_opening_question,
    parse_prompt_suggestions,
)
from app.services.knowledgebase_service import KnowledgebaseService
from app.services.selection_service import SelectionService

from .router import router
from .schemas import ChatbotAccessRequest


class _SourceCounts:
    """Sources linked to a knowledge base, counted by kind."""

    def __init__(self) -> None:
        self.files = 0
        self.courses = 0
        self.urls = 0


def _source_counts(
    session: Session, knowledge_base_ids: list[UUID]
) -> dict[UUID, _SourceCounts]:
    """Files, Moodle courses and web pages linked to each knowledge base, in one query."""
    rows = session.exec(
        select(
            KnowledgeBaseDatasourceLink.knowledge_base_id,
            DataSource.source_type,
            KnowledgeBaseDatasourceLink.selection,
        )
        .join(
            DataSource,
            col(DataSource.id) == KnowledgeBaseDatasourceLink.datasource_id,
        )
        .where(
            col(KnowledgeBaseDatasourceLink.knowledge_base_id).in_(knowledge_base_ids),
        )
    ).all()
    counts: dict[UUID, _SourceCounts] = {}
    for knowledge_base_id, source_type, selection in rows:
        selections = SelectionService.parse_selections(selection)
        entry = counts.setdefault(knowledge_base_id, _SourceCounts())
        if source_type == SourceType.FILE:
            entry.files += len(SelectionService.extract_file_ids(selections))
        elif source_type == SourceType.MOODLE:
            entry.courses += len(SelectionService.extract_course_ids(selections))
        elif source_type == SourceType.URL:
            entry.urls += len(SelectionService.extract_url_ids(selections))
    return counts


@router.get("/chatbots")
def get_chatbots(
    session: SessionDep,
    user: UserDep,
    skip: int = 0,
    limit: int = 100,
) -> list[ChatbotResponse]:
    """Get user's chatbots."""
    chatbots = ChatbotRepository(session).get_by_owner(user.id, skip=skip, limit=limit)
    source_counts = _source_counts(session, [c.knowledge_base_id for c in chatbots])
    no_sources = _SourceCounts()
    return [
        ChatbotResponse(
            id=chatbot.id,
            name=chatbot.name,
            description=chatbot.description,
            updated_at=chatbot.updated_at,
            status=KnowledgeBaseStatus(chatbot.knowledge_base.status),
            persona_type=ChatbotPersonaType(chatbot.persona_type),
            avatar_url=build_chatbot_avatar_url(
                chatbot.id, chatbot.avatar_storage_path
            ),
            file_count=source_counts.get(chatbot.knowledge_base_id, no_sources).files,
            course_count=source_counts.get(
                chatbot.knowledge_base_id, no_sources
            ).courses,
            url_count=source_counts.get(chatbot.knowledge_base_id, no_sources).urls,
        )
        for chatbot in chatbots
    ]


@router.get("/chatbots/{chatbot_id}/details")
def get_chatbot(
    chatbot_id: UUID,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> DetailedChatbotResponse:
    """Get a specific chatbot with detailed information (owner only)."""
    chatbot = chatbot_service.get_chatbot(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)
    return chatbot_service.build_detailed_response(chatbot)


@router.get("/chatbots/{chatbot_id}/info")
def get_chatbot_info(
    session: SessionDep,
    chatbot_id: UUID,
    user: OptionalUserDep,
) -> ChatbotInfoResponse:
    """Public probe for chatbot access requirements. No auth required; a
    logged-in owner is told they can edit the chatbot."""
    chatbot = ChatbotRepository(session).get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    return ChatbotInfoResponse(
        id=chatbot.id,
        access_level=ChatbotAccessLevel(chatbot.access_level),
        enabled=chatbot.enabled,
        status=KnowledgeBaseStatus(chatbot.knowledge_base.status),
        has_content=KnowledgebaseService(session).knowledge_base_has_content(
            chatbot.knowledge_base_id
        ),
        can_edit=user is not None and chatbot.owner_id == user.id,
    )


@router.post("/chatbots/{chatbot_id}/access")
def get_chatbot_public(
    session: SessionDep,
    chatbot_id: UUID,
    user: OptionalUserDep,
    access_request: ChatbotAccessRequest,
) -> PublicChatbotResponse:
    """Get full chatbot details after access verification.

    Access levels:
    - public: anyone can access
    - password: requires correct password in request body
    - private: requires authentication and ownership
    """
    chatbot = ChatbotRepository(session).get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_access(chatbot, user, access_request.password)

    return PublicChatbotResponse(
        id=chatbot.id,
        name=chatbot.name,
        description=chatbot.description,
        status=KnowledgeBaseStatus(chatbot.knowledge_base.status),
        enabled=chatbot.enabled,
        access_level=ChatbotAccessLevel(chatbot.access_level),
        persona_type=ChatbotPersonaType(chatbot.persona_type),
        prompt_suggestions=parse_prompt_suggestions(chatbot.prompt_suggestions),
        opening_question=parse_opening_question(chatbot.opening_question),
        persist_session=chatbot.persist_session,
        branding=build_chatbot_branding(chatbot),
    )
