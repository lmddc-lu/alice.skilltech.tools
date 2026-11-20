import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select
from starlette.responses import Response

from app.api_v2.deps import SessionDep
from app.core.rate_limit import limiter
from app.models.enums import ChatEndpoint, PiiChoice
from app.models.tables import Chatbot
from app.repositories.chatbot import ChatbotRepository
from app.services.chat_error_service import record_chat_completion_errors
from app.services.chat_preflight import ensure_chatbot_ready
from app.services.citation_service import (
    build_citations,
    build_debug_chunks,
    fetch_and_encode_citations,
)
from app.services.openai_stream_format import DONE_LINE, transform_stream_chunk
from app.services.persona_service import get_persona_for_chatbot
from app.services.pii_filter_service import redact_messages
from app.services.rag_service import (
    HayhooksMessage,
    KbStreamTarget,
    get_session_sources,
    kb_stream_target,
    stream_kb_answer,
)
from app.services.stream_guard import SSE_HEADERS, stream_with_error_reporting

logger = logging.getLogger(__name__)

router = APIRouter(tags=["openai_compat"])


class OpenAIChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class OpenAIChatRequest(BaseModel):
    messages: list[OpenAIChatMessage]
    model: str = "default"
    stream: bool = False
    # non-streaming only: also return every retrieved chunk in rank order,
    # with its text, for evaluating retrieval (e.g. benchmarks)
    include_retrieved_chunks: bool = False


@dataclass(frozen=True)
class _AnswerInputs:
    """The chatbot values an answer needs, read while the request session is
    open: it closes when the endpoint returns, before a streamed answer runs."""

    chatbot_id: uuid.UUID
    chatbot_name: str
    target: KbStreamTarget
    persona: str | None
    cite_sources: bool


def _resolve_chatbot(session: Session, token: str) -> Chatbot:
    """Look up chatbot by API token, raising appropriate HTTP errors."""
    chatbot: Chatbot | None = session.exec(
        select(Chatbot).where(Chatbot.token == token)
    ).first()
    if not chatbot:
        raise HTTPException(status_code=401, detail="Invalid API key")
    if not chatbot.api_enabled:
        raise HTTPException(
            status_code=403, detail="API access is not enabled for this chatbot"
        )
    if not chatbot.enabled:
        raise HTTPException(status_code=403, detail="Chatbot is disabled")
    return chatbot


def _extract_bearer_token(authorization: str | None) -> str:
    """Extract token from 'Bearer <token>' header."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=401, detail="Invalid Authorization header format"
        )
    return parts[1]


@router.post("/v1/chat/completions")
@limiter.limit("30/minute")
async def chat_completions(
    request: Request,
    body: OpenAIChatRequest,
    session: SessionDep,
    authorization: str | None = Header(None),
) -> Response:
    token = _extract_bearer_token(authorization)
    chatbot = _resolve_chatbot(session, token)
    kb = ensure_chatbot_ready(session, chatbot)

    ChatbotRepository(session).increment_chat_request_count(chatbot.id)
    inputs = _AnswerInputs(
        chatbot_id=chatbot.id,
        chatbot_name=chatbot.name,
        target=kb_stream_target(session, kb),
        persona=get_persona_for_chatbot(chatbot),
        cite_sources=bool(chatbot.cite_sources),
    )

    source_doc_token = f"alice-{uuid.uuid4()}"
    messages: list[HayhooksMessage] = [
        {"role": m.role, "content": m.content} for m in body.messages
    ]
    # No one to ask over the API: everything the filter detects is masked.
    if chatbot.pii_filter_enabled:
        messages = (
            await redact_messages(messages, [PiiChoice.MASK for _ in messages])
        ).messages

    if body.stream:
        if body.include_retrieved_chunks:
            raise HTTPException(
                status_code=400,
                detail="include_retrieved_chunks is only supported with stream=false",
            )
        return _streaming_response(inputs, messages, source_doc_token)

    result = await _non_streaming_response(
        inputs, messages, source_doc_token, body.include_retrieved_chunks
    )
    return JSONResponse(content=result)


def _streaming_response(
    inputs: _AnswerInputs,
    messages: list[HayhooksMessage],
    source_doc_token: str,
) -> StreamingResponse:
    response_id = f"chatcmpl-{uuid.uuid4()}"
    created = int(time.time())

    async def generate() -> AsyncGenerator[bytes]:
        collected_text = []
        stream = stream_kb_answer(
            messages,
            inputs.target,
            inputs.persona,
            source_doc_token,
            inputs.cite_sources,
        )
        async for chunk in stream:
            if not chunk:
                continue
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            # Rewrite each chunk's id/created/model, and drop any upstream
            # [DONE]; collect the assistant text for citation matching.
            out, content = transform_stream_chunk(
                text, inputs.chatbot_name, response_id, created
            )
            if content:
                collected_text.append(content)
            if out:
                yield out.encode("utf-8")

        # OpenAI-compatible terminator. It is sent before the citations event so
        # standard clients can stop here, while citation-aware clients keep
        # reading one more event past [DONE].
        yield DONE_LINE

        response_text = "".join(collected_text)
        citation_data = await fetch_and_encode_citations(
            source_doc_token, response_text
        )
        if citation_data:
            yield citation_data

    return StreamingResponse(
        stream_with_error_reporting(
            record_chat_completion_errors(
                generate(), inputs.chatbot_id, ChatEndpoint.OPENAI_COMPAT
            ),
            f"openai-compat stream (chatbot={inputs.chatbot_id})",
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


async def _non_streaming_response(
    inputs: _AnswerInputs,
    messages: list[HayhooksMessage],
    source_doc_token: str,
    include_retrieved_chunks: bool,
) -> dict[str, Any]:
    collected: list[str] = []
    stream = record_chat_completion_errors(
        stream_kb_answer(
            messages,
            inputs.target,
            inputs.persona,
            source_doc_token,
            inputs.cite_sources,
        ),
        inputs.chatbot_id,
        ChatEndpoint.OPENAI_COMPAT,
    )
    async for chunk in stream:
        if not chunk:
            continue
        text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
        for line in text.strip().split("\n"):
            line = line.strip()
            if not line.startswith("data:"):
                continue
            payload = line[len("data:") :].strip()
            if payload == "[DONE]":
                continue
            try:
                parsed = json.loads(payload)
                delta = parsed.get("choices", [{}])[0].get("delta", {})
                content = delta.get("content", "")
                if content:
                    collected.append(content)
            except (json.JSONDecodeError, IndexError):
                pass

    full_content = "".join(collected)

    citations = []
    sources: list[dict[str, Any]] = []
    try:
        sources = await get_session_sources(source_doc_token)
        if sources:
            citations = build_citations(sources, full_content)
    except Exception as e:
        logger.error(f"Error fetching citations for non-streaming response: {e}")

    result: dict[str, Any] = {
        "id": f"chatcmpl-{uuid.uuid4()}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": inputs.chatbot_name,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": full_content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        },
    }
    if citations:
        result["citations"] = citations
    if include_retrieved_chunks:
        # API token holders are end users: knowledge-only chunks stay hidden
        result["retrieved_chunks"] = [
            chunk
            for chunk in build_debug_chunks(sources)
            if not chunk["knowledge_only"]
        ]
    return result
