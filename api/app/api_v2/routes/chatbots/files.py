"""Read endpoints for the files linked to a chatbot's knowledge base.

File and text-entry management happens in the library (``/library/files``);
linking happens via ``PUT /chatbots/{id}/sources``.

- ``GET /chatbots/{id}/files``: owner listing with ingestion state
- ``GET /chatbots/{id}/files/{file_id}/text``: raw content of a free-text entry
- ``GET /chatbots/{id}/files/{file_id}/download``: stream a file (owner)
- ``GET /chatbots/{id}/files/{file_id}/parsed-content``: extracted text from the vector store
- ``GET /chatbots/{id}/files/{file_id}/preview``: stream a file to end-users (access-gated)
"""

import logging
from uuid import UUID

from fastapi import HTTPException, Query
from fastapi.responses import StreamingResponse

from app.api_v2.deps import (
    ChatbotServiceDep,
    OptionalUserDep,
    SessionDep,
    UserDep,
)
from app.api_v2.file_streaming import read_stored_text, stream_uploaded_file
from app.models.enums import JobFileErrorCode, JobFileState, SourceType
from app.models.schemas import FileParsedContent
from app.models.tables import Chatbot, DataSource, UploadedFile
from app.repositories.job import JobRepository
from app.services.access_service import AccessService
from app.services.chatbot_service import ChatbotService
from app.services.rag_service import get_file_parsed_content
from app.services.selection_service import SelectionService

from .router import router
from .schemas import (
    ChatbotFileInfo,
    ChatbotFilesResponse,
    TextEntryContentResponse,
)

logger = logging.getLogger(__name__)


def _get_linked_file(
    session: SessionDep,
    chatbot_service: ChatbotService,
    chatbot: Chatbot,
    file_id: UUID,
) -> UploadedFile:
    """The uploaded file, verified to be selected by the chatbot's KB. 404 otherwise."""
    kb_links = chatbot_service.get_knowledge_base_links(chatbot.knowledge_base_id)
    file_belongs = False
    for link in kb_links:
        datasource = session.get(DataSource, link.datasource_id)
        if not datasource or datasource.source_type != SourceType.FILE:
            continue
        selections = SelectionService.parse_selections(link.selection)
        if file_id in SelectionService.extract_file_ids(selections):
            file_belongs = True
            break

    if not file_belongs:
        raise HTTPException(status_code=404, detail="File not found in this chatbot")

    uploaded_file = session.get(UploadedFile, file_id)
    if not uploaded_file:
        raise HTTPException(status_code=404, detail="File not found")
    if not getattr(uploaded_file, "is_free_text", False):
        raise HTTPException(status_code=400, detail="File is not a text entry")

    storage = StorageManager()
    try:
        response = storage.client.get_object(
            bucket_name=storage.bucket_name,
            object_name=uploaded_file.storage_path,
        )
        content = response.read().decode("utf-8")
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to load text content")

    # strip .txt so the user sees the title they originally entered
    title = uploaded_file.original_filename
    if title.lower().endswith(".txt"):
        title = title[:-4]

    return TextEntryContentResponse(
        id=uploaded_file.id,
        title=title,
        content=content,
    )


@router.get("/chatbots/{chatbot_id}/files")
def get_chatbot_files(
    chatbot_id: UUID,
    session: SessionDep,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> ChatbotFilesResponse:
    """Get the list of files associated with a chatbot.

    Each file is enriched with ``ingestion_state`` and ``ingestion_error``
    from the latest job's ``JobFile`` row, so the frontend doesn't have
    to stitch a separate ``/job-status`` call to show ingestion failures.
    """
    chatbot = chatbot_service.get_chatbot(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    kb_links = chatbot_service.get_knowledge_base_links(chatbot.knowledge_base_id)

    job_repo = JobRepository(session)
    latest_job = job_repo.get_latest_for_knowledge_base(chatbot.knowledge_base_id)
    job_file_by_id = (
        {jf.external_file_id: jf for jf in job_repo.get_job_files(latest_job.id)}
        if latest_job is not None
        else {}
    )

    files: list[ChatbotFileInfo] = []
    for link in kb_links:
        datasource = session.get(DataSource, link.datasource_id)
        if not datasource or datasource.source_type != SourceType.FILE:
            continue

        selections = SelectionService.parse_selections(link.selection)
        file_ids = SelectionService.extract_file_ids(selections)

        for file_id in file_ids:
            uploaded_file = session.get(UploadedFile, file_id)
            if not uploaded_file:
                continue
            job_file = job_file_by_id.get(str(uploaded_file.id))
            files.append(
                ChatbotFileInfo(
                    id=uploaded_file.id,
                    filename=uploaded_file.original_filename,
                    size=uploaded_file.file_size,
                    mime_type=uploaded_file.mime_type,
                    upload_date=uploaded_file.upload_date,
                    status=uploaded_file.status,
                    is_free_text=uploaded_file.is_free_text,
                    ingestion_state=(
                        JobFileState(job_file.state) if job_file else None
                    ),
                    ingestion_error=job_file.error_message if job_file else None,
                    ingestion_error_code=(
                        JobFileErrorCode(job_file.error_code)
                        if job_file and job_file.error_code
                        else None
                    ),
                )
            )

    return ChatbotFilesResponse(chatbot_id=chatbot.id, files=files)


@router.get("/chatbots/{chatbot_id}/files/{file_id}/download")
def download_file(
    chatbot_id: UUID,
    file_id: UUID,
    session: SessionDep,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> StreamingResponse:
    """Stream a chatbot file to the browser for preview or download."""
    chatbot = chatbot_service.get_chatbot(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    uploaded_file = _get_linked_file(session, chatbot_service, chatbot, file_id)
    return stream_uploaded_file(uploaded_file)


@router.get("/chatbots/{chatbot_id}/files/{file_id}/parsed-content")
async def get_file_parsed_content_endpoint(
    chatbot_id: UUID,
    file_id: UUID,
    session: SessionDep,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> FileParsedContent:
    """Return the full extracted/parsed text of a file from its vector store chunks."""
    chatbot = chatbot_service.get_chatbot(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    uploaded_file = _get_linked_file(session, chatbot_service, chatbot, file_id)

    return await get_file_parsed_content(
        index_name=str(chatbot.knowledge_base_id),
        file_name=uploaded_file.original_filename,
        file_id=str(uploaded_file.id),
    )


@router.get("/chatbots/{chatbot_id}/files/{file_id}/preview")
def preview_file(
    chatbot_id: UUID,
    file_id: UUID,
    session: SessionDep,
    user: OptionalUserDep,
    chatbot_service: ChatbotServiceDep,
    password: str | None = Query(default=None),
) -> StreamingResponse:
    """Preview/download a chatbot file with the same access rules as chat."""
    chatbot = chatbot_service.get_chatbot(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.check_can_chat(chatbot, user, password)

    kb_links = chatbot_service.get_knowledge_base_links(chatbot.knowledge_base_id)
    file_belongs_to_chatbot = False
    for link in kb_links:
        datasource = session.get(DataSource, link.datasource_id)
        if not datasource or datasource.source_type != SourceType.FILE:
            continue
        selections = SelectionService.parse_selections(link.selection)
        file_ids = SelectionService.extract_file_ids(selections)
        if UUID(file_id) in file_ids:
            file_belongs_to_chatbot = True
            break

    if not file_belongs_to_chatbot:
        raise HTTPException(status_code=404, detail="File not found in this chatbot")

    uploaded_file = session.get(UploadedFile, UUID(file_id))
    if not uploaded_file:
        raise HTTPException(status_code=404, detail="File not found")

    storage = StorageManager()
    try:
        response = storage.client.get_object(
            bucket_name=storage.bucket_name,
            object_name=uploaded_file.storage_path,
        )
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve file")

    inline_types = {"application/pdf", "text/plain", "text/html", "text/csv"}
    disposition_type = (
        "inline" if uploaded_file.mime_type in inline_types else "attachment"
    )
    return stream_uploaded_file(uploaded_file)
