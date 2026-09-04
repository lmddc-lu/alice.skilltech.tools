"""Library file endpoints: the user's personal pool of uploads and text entries.

- ``GET    /library/files``: list the user's files with their linked chatbots
- ``POST   /library/files``: upload files into the library
- ``POST   /library/text-entries``: create a free-text entry
- ``PUT    /library/text-entries/{file_id}``: edit a free-text entry in place
- ``PUT    /library/files/{file_id}/knowledge-only``: set whether a file is knowledge only
- ``PUT    /library/files/{file_id}/name``: rename a file, keeping its extension
- ``DELETE /library/files/{file_id}``: delete a file (blocked while linked)
- ``GET    /library/files/{file_id}/download``: stream a file to the browser
- ``GET    /library/files/{file_id}/text``: raw content of a free-text entry
"""

import hashlib
import logging
import tempfile
from pathlib import PurePath
from typing import Any
from uuid import UUID

import httpx
from fastapi import File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from app.api_v2.deps import SessionDep, UserDep
from app.api_v2.file_streaming import read_stored_text, stream_uploaded_file
from app.api_v2.routes.chatbots.schemas import TextEntryContentResponse
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.storage import StorageManager
from app.models.schemas import FileUploadRequest, UploadedFileResponse
from app.models.tables import Chatbot
from app.models.tables import UploadedFile as UploadedFileRow
from app.services.file_upload_service import (
    LIBRARY_MAX_FILE_BYTES,
    LibraryUploadError,
    file_upload_manager,
)
from app.services.library_service import LibraryService
from app.services.rag_service import IndexedFileRenameError, rename_indexed_file

from .linked_sync import sync_linked_chatbots
from .router import router
from .schemas import (
    LibraryFileInfo,
    LibraryFileKnowledgeOnlyUpdate,
    LibraryFileRename,
    LibraryFilesResponse,
    LibraryTextEntryCreate,
    LibraryTextEntryUpdate,
    LibraryTextEntryUpdateResponse,
    LibraryUploadFailure,
    LibraryUploadResponse,
    LinkedChatbotInfo,
)

logger = logging.getLogger(__name__)


def _build_file_info(
    uploaded_file: UploadedFileRow, linked_chatbots: list[Chatbot]
) -> LibraryFileInfo:
    return LibraryFileInfo(
        id=uploaded_file.id,
        filename=uploaded_file.original_filename,
        size=uploaded_file.file_size,
        mime_type=uploaded_file.mime_type,
        upload_date=uploaded_file.upload_date,
        status=str(uploaded_file.status),
        is_free_text=uploaded_file.is_free_text,
        knowledge_only=uploaded_file.knowledge_only,
        linked_chatbots=[
            LinkedChatbotInfo(id=chatbot.id, name=chatbot.name)
            for chatbot in linked_chatbots
        ],
    )


def _file_info_from_upload(uploaded: UploadedFileResponse) -> LibraryFileInfo:
    return LibraryFileInfo(
        id=uploaded.id,
        filename=uploaded.original_filename,
        size=uploaded.file_size,
        mime_type=uploaded.mime_type,
        upload_date=uploaded.upload_date,
        status=str(uploaded.status),
        is_free_text=uploaded.is_free_text,
        # new uploads are always citable; the owner flags them afterwards
        knowledge_only=False,
        linked_chatbots=[],
    )


def _with_extension(name: str, extension: str) -> str:
    """Return name ending in extension, appending it unless already there."""
    if name.lower().endswith(extension.lower()):
        return name
    return f"{name}{extension}"


def _upload_refused(error: LibraryUploadError) -> HTTPException:
    """409 carrying the refusal code, so the UI shows a translated message."""
    return HTTPException(
        status_code=409,
        detail={"message": error.message, "error_code": error.code},
    )


def _strip_txt_extension(filename: str) -> str:
    """Return the user-entered title of a free-text entry."""
    if filename.lower().endswith(".txt"):
        return filename[:-4]
    return filename


@router.get("/library/files")
def list_library_files(
    session: SessionDep,
    user: UserDep,
) -> LibraryFilesResponse:
    """List the user's library files with the chatbots each one is linked to."""
    library = LibraryService(session)
    pool = library.get_file_pool(user)
    if pool is None:
        return LibraryFilesResponse(
            files=[],
            total_files=0,
            storage_limit_bytes=settings.LIBRARY_STORAGE_LIMIT_BYTES,
        )

    files = sorted(pool.uploaded_files, key=lambda f: f.upload_date, reverse=True)
    linked_by_file = library.get_linked_chatbots_by_file(pool.id)

    file_infos = [
        _build_file_info(uploaded_file, linked_by_file.get(uploaded_file.id, []))
        for uploaded_file in files
    ]
    return LibraryFilesResponse(
        files=file_infos,
        total_files=len(file_infos),
        storage_limit_bytes=settings.LIBRARY_STORAGE_LIMIT_BYTES,
    )


@router.post("/library/files")
@limiter.limit("20/minute")
async def upload_library_files(
    request: Request,
    session: SessionDep = None,  # type: ignore[assignment]
    user: UserDep = None,  # type: ignore[assignment]
    files: list[UploadFile] = File(...),
) -> LibraryUploadResponse:
    """Upload files into the user's library pool.

    Per-file failures (unsupported type, size limit, storage error) are
    reported in ``failed`` instead of failing the whole batch.
    """
    if not files:
        raise HTTPException(status_code=400, detail="At least one file is required")

    library = LibraryService(session)
    pool = library.get_or_create_file_pool(user)

    uploaded: list[LibraryFileInfo] = []
    failed: list[LibraryUploadFailure] = []
    for file in files:
        try:
            uploaded_file = await file_upload_manager.upload_file(
                session=session,
                user=user,
                datasource_id=pool.id,
                upload_file=file,
                upload_request=FileUploadRequest(tags=["library"], overwrite=False),
            )
            uploaded.append(_file_info_from_upload(uploaded_file))
        except LibraryUploadError as e:
            failed.append(
                LibraryUploadFailure(
                    filename=file.filename or "unknown",
                    error=e.message,
                    error_code=e.code,
                )
            )
        except HTTPException as e:
            failed.append(
                LibraryUploadFailure(
                    filename=file.filename or "unknown",
                    error=str(e.detail),
                    error_code=None,
                )
            )

    return LibraryUploadResponse(uploaded=uploaded, failed=failed)


@router.post("/library/text-entries")
async def create_library_text_entry(
    body: LibraryTextEntryCreate,
    session: SessionDep,
    user: UserDep,
) -> LibraryFileInfo:
    """Create a free-text entry in the user's library pool."""
    library = LibraryService(session)
    pool = library.get_or_create_file_pool(user)

    try:
        uploaded_text = await file_upload_manager.upload_text(
            session=session,
            user=user,
            datasource_id=pool.id,
            title=body.title,
            content=body.content,
        )
    except LibraryUploadError as e:
        raise _upload_refused(e) from e
    return _file_info_from_upload(uploaded_text)


@router.put("/library/text-entries/{file_id}")
async def update_library_text_entry(
    file_id: UUID,
    body: LibraryTextEntryUpdate,
    session: SessionDep,
    user: UserDep,
) -> LibraryTextEntryUpdateResponse:
    """Edit a free-text entry in place.

    The stored object is overwritten under the same file id; every chatbot
    linking the entry is re-indexed so its chunks pick up the new content
    (the worker replaces chunks whose content etag changed).
    """
    library = LibraryService(session)
    uploaded_file = library.get_owned_file(user, file_id)
    if not uploaded_file.is_free_text:
        raise HTTPException(status_code=400, detail="File is not a text entry")

    title = body.title.strip()
    base_name = _with_extension(title, ".txt")
    file_bytes = body.content.encode("utf-8")
    if len(file_bytes) > LIBRARY_MAX_FILE_BYTES:
        raise HTTPException(status_code=400, detail="Text exceeds 100MB limit")

    # the pool lock is held until the commit below, after the new content
    # is stored
    try:
        file_upload_manager.check_storage_limit(
            session,
            uploaded_file.datasource_id,
            len(file_bytes) - uploaded_file.file_size,
        )
    except LibraryUploadError as e:
        raise _upload_refused(e) from e

    storage = StorageManager()
    with tempfile.NamedTemporaryFile() as temp_file:
        temp_file.write(file_bytes)
        temp_file.flush()
        success = storage.upload_file(
            local_path=temp_file.name,
            storage_path=uploaded_file.storage_path,
            content_type="text/plain",
        )
        if not success:
            raise HTTPException(status_code=500, detail="Failed to store text content")

    uploaded_file.original_filename = base_name
    uploaded_file.file_size = len(file_bytes)
    uploaded_file.file_hash = hashlib.sha256(file_bytes).hexdigest()
    session.commit()

    sync = await sync_linked_chatbots(
        session, user, library.get_chatbots_linking_file(file_id)
    )

    return LibraryTextEntryUpdateResponse(
        id=uploaded_file.id,
        title=_strip_txt_extension(uploaded_file.original_filename),
        content=body.content,
        chatbots_reindexed=len(sync.chatbots_syncing),
        reindex_errors=sync.sync_errors,
    )


@router.put("/library/files/{file_id}/knowledge-only")
def update_library_file_knowledge_only(
    file_id: UUID,
    body: LibraryFileKnowledgeOnlyUpdate,
    session: SessionDep,
    user: UserDep,
) -> LibraryFileInfo:
    """Set whether a file is knowledge only.

    A knowledge-only file still feeds the answers of the chatbots linking it,
    but they never cite it and end users can never preview or download it.
    Applied at query time, so no re-index is needed.
    """
    library = LibraryService(session)
    uploaded_file = library.get_owned_file(user, file_id)
    uploaded_file.knowledge_only = body.knowledge_only
    session.commit()
    session.refresh(uploaded_file)
    logger.info(
        "Updated library file knowledge only",
        extra={
            "file_id": str(file_id),
            "user_id": str(user.id),
            "knowledge_only": body.knowledge_only,
        },
    )
    return _build_file_info(uploaded_file, library.get_chatbots_linking_file(file_id))


@router.put("/library/files/{file_id}/name")
async def rename_library_file(
    file_id: UUID,
    body: LibraryFileRename,
    session: SessionDep,
    user: UserDep,
) -> LibraryFileInfo:
    """Rename a library file, keeping its extension.

    Citations read a file's name from its indexed chunks, so the new name is
    first written on the chunks of every chatbot linking the file, then saved
    in the library: answers show it right away, without a re-index. When a
    chatbot's index cannot be updated the rename fails with 502 and the
    library keeps the old name; a chatbot already updated gets the old name
    back at its next sync, which re-indexes the file under the library name.
    """
    library = LibraryService(session)
    uploaded_file = library.get_owned_file(user, file_id)
    new_name = _with_extension(
        body.name, PurePath(uploaded_file.original_filename).suffix
    )
    linked_chatbots = library.get_chatbots_linking_file(file_id)

    for chatbot in linked_chatbots:
        try:
            documents_renamed = await rename_indexed_file(
                index_name=str(chatbot.knowledge_base_id),
                file_id=str(file_id),
                file_name=new_name,
            )
        except (httpx.HTTPError, IndexedFileRenameError) as e:
            logger.error(
                "Failed to rename library file in chatbot index",
                extra={
                    "file_id": str(file_id),
                    "chatbot_id": str(chatbot.id),
                    "knowledge_base_id": str(chatbot.knowledge_base_id),
                    "error": str(e),
                },
            )
            raise HTTPException(
                status_code=502,
                detail=f"Could not rename the file in chatbot '{chatbot.name}': {e}",
            ) from e
        logger.info(
            "Renamed library file in chatbot index",
            extra={
                "file_id": str(file_id),
                "chatbot_id": str(chatbot.id),
                "documents_renamed": documents_renamed,
            },
        )

    uploaded_file.original_filename = new_name
    session.commit()
    session.refresh(uploaded_file)
    logger.info(
        "Renamed library file",
        extra={"file_id": str(file_id), "user_id": str(user.id)},
    )
    return _build_file_info(uploaded_file, linked_chatbots)


@router.delete("/library/files/{file_id}")
def delete_library_file(
    file_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> dict[str, Any]:
    """Delete a library file. Refused while any chatbot still links it."""
    library = LibraryService(session)
    uploaded_file = library.get_owned_file(user, file_id)

    linked_chatbots = library.get_chatbots_linking_file(file_id)
    if linked_chatbots:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cannot delete file. It is used by chatbots.",
                "linked_chatbots": [chatbot.name for chatbot in linked_chatbots],
                "chatbot_count": len(linked_chatbots),
                "suggestion": "Unlink the file from those chatbots first.",
            },
        )

    # storage first so a failure surfaces before the row disappears;
    # deleting an already-absent object succeeds, so retries stay safe
    if uploaded_file.storage_path:
        deleted = StorageManager().delete_file(uploaded_file.storage_path)
        if not deleted:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to delete stored object {uploaded_file.storage_path}",
            )

    session.delete(uploaded_file)
    session.commit()
    logger.info(
        "Deleted library file",
        extra={"file_id": str(file_id), "user_id": str(user.id)},
    )

    return {"message": "File deleted successfully", "file_id": str(file_id)}


@router.get("/library/files/{file_id}/download")
def download_library_file(
    file_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> StreamingResponse:
    """Stream a library file to the browser for preview or download."""
    uploaded_file = LibraryService(session).get_owned_file(user, file_id)
    return stream_uploaded_file(uploaded_file)


@router.get("/library/files/{file_id}/text")
def get_library_text_entry(
    file_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> TextEntryContentResponse:
    """Return the raw content of a free-text entry for editing."""
    uploaded_file = LibraryService(session).get_owned_file(user, file_id)
    if not uploaded_file.is_free_text:
        raise HTTPException(status_code=400, detail="File is not a text entry")

    content = read_stored_text(uploaded_file.storage_path)
    return TextEntryContentResponse(
        id=uploaded_file.id,
        title=_strip_txt_extension(uploaded_file.original_filename),
        content=content,
    )
