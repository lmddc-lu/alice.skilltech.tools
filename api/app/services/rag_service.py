import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any, Literal, TypedDict

import httpx
import requests
from fastapi import HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from app.core.config import settings
from app.models.schemas import FileParsedContent
from app.models.tables import KnowledgeBase
from app.services.index_manifest import (
    EmbeddingWireConfig,
    wire_config_for_manifest,
    wire_embedding_config,
)
from app.services.library_service import LibraryService


class HayhooksMessage(TypedDict):
    """Chat message shape sent over HTTP to Hayhooks.

    Wire contract, not the DB model (app.models.ChatMessage).
    """

    role: Literal["user", "assistant", "system"]
    content: str


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# cap concurrent Haystack inference requests; excess waits in queue
HAYSTACK_INFERENCE_SEMAPHORE = asyncio.Semaphore(4)

# The reverse proxy in front of the deployment kills any response silent for 90s, so every
# budget here must stay below that: a stalled upstream has to surface as our
# own timeout (logged, reported to the client as an SSE error event) instead
# of an anonymous proxy 504. read is the maximum silence between two chunks
# of the Hayhooks stream, not the total response time.
HAYHOOKS_STREAM_TIMEOUT = httpx.Timeout(connect=10.0, read=80.0, write=30.0, pool=10.0)


async def check_collection_exists(index_name: str) -> bool:
    """Check if a collection exists in Hayhooks."""
    api_url = f"{settings.HAYSTACK_INGESTION_URL}/document_management/run"
    headers = {"Content-Type": "application/json"}

    payload = {"action": "stats", "index_name": index_name}

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                api_url, headers=headers, json=payload, timeout=10.0
            )
            response.raise_for_status()

            data = response.json()
            logger.info(f"{str(data)}")
            exists: bool = bool(data.get("result", {}).get("success", False))

            logger.info(f"Collection '{index_name}' exists: {exists}")
            return exists

    except httpx.TimeoutException:
        logger.error(f"Timeout checking collection '{index_name}'")
        return False
    except httpx.ConnectError:
        logger.error("Could not connect to Hayhooks service")
        raise HTTPException(
            status_code=503, detail="Could not connect to Hayhooks service"
        )
    except httpx.HTTPStatusError as e:
        logger.error(f"Hayhooks API error during health check: {e.response.text}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error checking collection: {str(e)}")
        return False


async def validate_collection_before_query(index_name: str) -> None:
    """Raises HTTPException 404 if the collection doesn't exist."""
    exists = await check_collection_exists(index_name)

    if not exists:
        error_msg = f"Collection '{index_name}' does not exist. "
        logger.error(error_msg)
        raise HTTPException(status_code=404, detail=error_msg)


class _HayhooksResultStatus(BaseModel):
    success: bool


class _HayhooksStatusReply(BaseModel):
    result: _HayhooksResultStatus


class _HayhooksFileContent(BaseModel):
    total_chunks: int
    content: str


class _HayhooksFileContentReply(BaseModel):
    result: _HayhooksFileContent


async def _fetch_file_content(
    index_name: str, file_id: str | None, file_name: str | None
) -> _HayhooksFileContent | None:
    """Fetch file content from hayhooks by file_id (preferred) or file_name. Returns None on not-found."""
    api_url = f"{settings.HAYSTACK_INGESTION_URL}/document_management/run"
    headers = {"Content-Type": "application/json"}
    payload = {
        "action": "get_file_content",
        "index_name": index_name,
    }
    if file_id:
        payload["file_id"] = file_id
    if file_name:
        payload["file_name"] = file_name

    async with httpx.AsyncClient() as client:
        response = await client.post(
            api_url, headers=headers, json=payload, timeout=30.0
        )
        response.raise_for_status()

        if not _HayhooksStatusReply.model_validate_json(
            response.content
        ).result.success:
            return None
        return _HayhooksFileContentReply.model_validate_json(response.content).result


class IndexedFileRenameError(Exception):
    """The RAG pipeline could not write a file's new name on its chunks."""


class _HayhooksRenameResult(BaseModel):
    success: bool
    documents_renamed: int
    error: str | None


class _HayhooksRenameReply(BaseModel):
    result: _HayhooksRenameResult


async def rename_indexed_file(index_name: str, file_id: str, file_name: str) -> int:
    """Write a file's new display name on its chunks in one index.

    Citations read the name from the chunks, so this is what makes a rename
    show in answers without a re-index. Returns the number of chunks renamed
    (0 when the file is not indexed there yet). Raises
    ``IndexedFileRenameError`` when the pipeline reports a failure and
    ``httpx.HTTPError`` when it cannot be reached.
    """
    api_url = f"{settings.HAYSTACK_INGESTION_URL}/document_management/run"
    payload = {
        "action": "rename",
        "index_name": index_name,
        "file_id": file_id,
        "file_name": file_name,
    }
    async with httpx.AsyncClient() as client:
        response = await client.post(api_url, json=payload, timeout=30.0)
        response.raise_for_status()

    result = _HayhooksRenameReply.model_validate_json(response.content).result
    if not result.success:
        raise IndexedFileRenameError(
            f"Renaming file {file_id} in index {index_name} failed: {result.error}"
        )
    return result.documents_renamed


async def get_file_parsed_content(
    index_name: str,
    file_name: str,
    file_id: str | None,
) -> FileParsedContent:
    """Return parsed text of a file from its chunks in Qdrant.

    Looks up by file_id (preferred) with file_name as fallback. The returned
    file_name is file_name, or file_id when file_name is empty.
    """
    if not file_id and not file_name:
        raise ValueError("get_file_parsed_content needs a file_id or a file_name")
    lookup_label = file_id or file_name
    try:
        result = await _fetch_file_content(
            index_name, file_id=file_id, file_name=file_name
        )
        if result:
            return FileParsedContent(
                file_name=file_name or lookup_label,
                total_chunks=result.total_chunks,
                content=result.content,
            )

        logger.warning(
            "No documents found: index=%s, file_id=%s, file_name=%s",
            index_name,
            file_id,
            file_name,
        )
        raise HTTPException(
            status_code=404,
            detail=f"No documents found for: {lookup_label}",
        )

    except httpx.TimeoutException:
        logger.error(f"Timeout retrieving parsed content for '{lookup_label}'")
        raise HTTPException(status_code=504, detail="Request to Hayhooks timed out")
    except httpx.ConnectError:
        logger.error("Could not connect to Hayhooks for file content retrieval")
        raise HTTPException(
            status_code=503, detail="Could not connect to Hayhooks service"
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving parsed content for '{lookup_label}': {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


async def chat_with_hayhooks_stream(
    index_name: str,
    conversation_history: list[HayhooksMessage] | None = None,
    top_k: int = 5,
    persona: str | None = None,
    source_doc_token: str | None = None,
    skip_validation: bool = False,
    cite_sources: bool = True,
    embedding_config: EmbeddingWireConfig | None = None,
    *,
    knowledge_only_file_ids: list[str],
) -> AsyncIterator[bytes]:
    """Stream a response from the Hayhooks RAG pipeline.

    ``embedding_config`` is the identity to embed the query with; pass the
    collection's stored config so it is served with the model it was built with.
    Falls back to the desired config when omitted.

    ``knowledge_only_file_ids`` are files the pipeline shows the LLM without a
    source id or file name, and marks as knowledge only in the session sources.
    """
    if not skip_validation:
        await validate_collection_before_query(index_name)

    api_url = f"{settings.HAYSTACK_INFERENCE_URL}/chat/completions"
    headers = {"Content-Type": "application/json"}

    payload = {
        "model": "rag_query",
        "stream": True,
        "index_name": index_name,
        "messages": conversation_history,
        "top_k": top_k,
        "system_prompt": persona,
        "custom_id": source_doc_token if source_doc_token else "empty",
        "cite_sources": cite_sources,
        "knowledge_only_file_ids": knowledge_only_file_ids,
        # dictate the embedding config so the query embeds with the same model
        # the collection was built with (must match what ingest sent).
        "embedding_config": embedding_config or wire_embedding_config(),
    }

    request_start = time.monotonic()
    try:
        async with HAYSTACK_INFERENCE_SEMAPHORE:
            slot_wait = time.monotonic() - request_start
            if slot_wait > 1.0:
                logger.warning(
                    "Inference slot wait: %.1fs (index=%s)", slot_wait, index_name
                )

            async with httpx.AsyncClient() as client:
                async with client.stream(
                    "POST",
                    api_url,
                    headers=headers,
                    json=payload,
                    timeout=HAYHOOKS_STREAM_TIMEOUT,
                ) as response:
                    # The body must be read before raising: .text on an unread
                    # streamed response raises ResponseNotRead, which would
                    # mask the actual Hayhooks error in the handler below.
                    if response.status_code >= 400:
                        error_body = (await response.aread()).decode(
                            "utf-8", errors="replace"
                        )
                        logger.error(
                            "Hayhooks returned %s for index=%s: %s",
                            response.status_code,
                            index_name,
                            error_body,
                        )
                        raise HTTPException(
                            status_code=response.status_code,
                            detail=f"Hayhooks API error: {error_body}",
                        )

                    first_byte_at: float | None = None
                    async for line in response.aiter_lines():
                        if first_byte_at is None:
                            first_byte_at = time.monotonic()
                        if line:
                            yield line.encode() + b"\n"

                    logger.info(
                        "Hayhooks stream done: first byte %.1fs, total %.1fs (index=%s)",
                        (first_byte_at or time.monotonic()) - request_start,
                        time.monotonic() - request_start,
                        index_name,
                    )

    except httpx.TimeoutException as e:
        logger.error(
            "Hayhooks stream timed out (%s) after %.1fs (index=%s, read budget %ss)",
            type(e).__name__,
            time.monotonic() - request_start,
            index_name,
            HAYHOOKS_STREAM_TIMEOUT.read,
        )
        raise HTTPException(status_code=504, detail="Request to Hayhooks timed out")
    except httpx.ConnectError:
        raise HTTPException(
            status_code=503, detail="Could not connect to Hayhooks service"
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error calling Hayhooks: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error")


async def get_session_sources(session_id: str) -> list[dict[str, Any]]:
    """Fetch sources from hayhooks session_manager after streaming completes.

    session_id is the custom_id from the streaming request. Returns
    dicts with file_name, chunk_index, total_chunks, headings.
    """
    api_url = f"{settings.HAYSTACK_INFERENCE_URL}/session_manager/run"
    headers = {"Content-Type": "application/json"}
    payload = {"action": "get_sources", "session_id": session_id}

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                api_url, headers=headers, json=payload, timeout=10.0
            )
            response.raise_for_status()
            data = response.json()
            result = data.get("result", {})
            sources: list[dict[str, Any]] = result.get("sources", [])
            return sources
    except httpx.TimeoutException:
        logger.error(f"Timeout fetching sources for session {session_id}")
        return []
    except httpx.ConnectError:
        logger.error("Could not connect to Hayhooks for source retrieval")
        return []
    except Exception as e:
        logger.error(f"Error fetching sources for session {session_id}: {e}")
        return []


def delete_knowledge_by_local_id(local_kb_id: str) -> bool:
    api_url = f"{settings.HAYSTACK_INGESTION_URL}/document_management/run"
    headers = {"Content-Type": "application/json"}
    payload = {
        "action": "delete",
        "index_name": str(local_kb_id),
        "confirm_index_deletion": True,
    }

    logger.info(f"Sending request to Hayhooks: {api_url}")
    logger.debug(f"Payload: {json.dumps(payload, indent=2)}")

    try:
        response = requests.post(api_url, headers=headers, json=payload, timeout=60)
        response.raise_for_status()

        hayhooks_result = response.json()

        logger.info(f"Knowledge base {local_kb_id} deleted: {hayhooks_result}")
    except Exception as e:
        logger.error(f"Error deleting knowledge base: {e}")
        return False

    return True


async def chat_with_knowledgebase_stream(
    messages: list[HayhooksMessage],
    knowledgebase_id: str,
    chatbot: Chatbot,
    session: Session,
    source_doc_token: str | None = None,
    pii_unredact_map: dict[str, str] | None = None,
) -> AsyncIterator[bytes]:
    """Stream a chat response using the chatbot's persona.

    When the PII filter is on, user messages are redacted before reaching the
    LLM. If ``pii_unredact_map`` is provided, the placeholder->surface mapping is
    written into it (in place) so the caller can reverse the redaction on the
    streamed response. Redaction runs before the first chunk is yielded, so the
    map is populated by the time the caller consumes any output.
    """
    cite_sources = getattr(chatbot, "cite_sources", True)

    # Redact PII from user messages before they reach the LLM when enabled.
    # Lazy import avoids a module-level cycle (pii_filter_service imports
    # HayhooksMessage from this module).
    if getattr(chatbot, "pii_filter_enabled", False):
        from app.services.pii_filter_service import redact_messages

        messages, mapping = await redact_messages(messages)
        if pii_unredact_map is not None:
            pii_unredact_map.update(mapping)
        if mapping:
            # Log placeholder keys
            logger.info(
                "PII filter: redacted %d placeholder(s), sent %s to the LLM",
                len(mapping),
                sorted(mapping),
            )

    async for chunk in chat_with_kb_stream(
        messages, knowledgebase_id, chatbot, session, source_doc_token, cite_sources
    ):
        yield chunk


async def chat_with_kb_stream(
    messages: list[HayhooksMessage],
    knowledgebase_id: str,
    chatbot: Chatbot,
    session: Session,
    source_doc_token: str | None = None,
    cite_sources: bool = True,
) -> AsyncIterator[bytes]:
    """Yield streaming chunks for a local KB chat via Hayhooks."""
    statement = select(KnowledgeBase).where(KnowledgeBase.id == knowledgebase_id)
    knowledgebase = session.exec(statement).first()

    if not knowledgebase:
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    if knowledgebase.status != KnowledgeBaseStatus.READY:
        raise HTTPException(
            status_code=400,
            detail=f"Knowledge base is not ready for querying. Current status: {knowledgebase.status}",
        )

    conversation_history = messages
    persona = get_persona_for_chatbot(chatbot)
    index_name = str(knowledgebase_id)

    # Query with the model this collection was actually built with (its stored
    # manifest), not the current desired one, so a model swap stays correct
    # until this KB is reindexed. Falls back to desired when unstamped.
    embedding_config = wire_config_for_manifest(knowledgebase.index_manifest)

    # KB status was already checked above, skip the redundant Hayhooks
    # collection check; doing both doubles load under concurrency.
    async for chunk in chat_with_hayhooks_stream(
        index_name=index_name,
        conversation_history=conversation_history,
        persona=persona,
        source_doc_token=source_doc_token,
        skip_validation=True,
        cite_sources=cite_sources,
        embedding_config=embedding_config,
    ):
        yield chunk
