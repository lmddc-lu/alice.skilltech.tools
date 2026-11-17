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
            last_sync_error=None if reindex_ok else SyncErrorCode.FAILED,
            course_count=len(uploaded_files),
            chatbot_token="",
            chatbot_url=f"{settings.FRONTEND_HOST}/chat/{chatbot.id}",
            datasource_types=["FILE"],
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating chatbot from files: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Failed to create chatbot: {str(e)}"
        )


@router.post("/chatbots/create-from-moodle")
async def create_chatbot_from_moodle(
    name: str = Form(...),
    description: str | None = Form(None),
    persona: str | None = Form(None),
    persona_type: ChatbotPersonaType = Form(default=ChatbotPersonaType.ASSISTANT),
    prompt_suggestions: str | None = Form(None),
    cite_sources: bool = Form(default=True),
    moodle_url: str = Form(...),
    moodle_token: str = Form(...),
    course_ids: str = Form(...),
    force_ocr: bool = Form(default=False),
    files: list[UploadFile] = File(default=[]),
    text_entries: str = Form(default="[]"),
    session: SessionDep = None,  # type: ignore[assignment]
    user: UserDep = None,  # type: ignore[assignment]
    file_service: FileServiceDep = None,  # type: ignore[assignment]
    datasource_service: DatasourceServiceDep = None,  # type: ignore[assignment]
) -> DetailedChatbotResponse:
    """Create a chatbot from Moodle courses and optionally additional files.

    ``text_entries`` is an optional JSON array of ``{title, content}``
    objects persisted as free-text files alongside any uploads.
    """
    try:
        parsed_text_entries = json.loads(text_entries) if text_entries else []
        if not isinstance(parsed_text_entries, list):
            raise ValueError("text_entries must be a JSON array")
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(
            status_code=400, detail=f"Invalid text_entries format: {str(e)}"
        )
    chatbot_repo = ChatbotRepository(session)
    kb_repo = KnowledgeBaseRepository(session)
    indexing_service = IndexingService(router.broker)

    try:
        parsed_course_ids = json.loads(course_ids)
        if not isinstance(parsed_course_ids, list) or len(parsed_course_ids) == 0:
            raise ValueError("course_ids must be a non-empty array")
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid course_ids format. Must be a JSON array: {str(e)}",
        )

    try:
        moodle_datasource_create = DataSourceCreate(
            name=f"Moodle courses for: {name}",
            source_type=SourceType.MOODLE,
            moodle_config=MoodleConfigCreate(
                domain=moodle_url.rstrip("/"), token=moodle_token
            ),
            cite_sources=body.cite_sources,
        ),
    )
    return chatbot_service.build_detailed_response(chatbot)
