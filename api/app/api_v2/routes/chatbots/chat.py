"""Streaming chat endpoint for end-users interacting with a chatbot."""

import json
import logging
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api_v2.deps import OptionalUserDep, SessionDep
from app.core.rate_limit import limiter
from app.models.enums import ChatEndpoint, PiiChoice
from app.repositories.chatbot import ChatbotRepository
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.repositories.user import UserRepository
from app.services.access_service import AccessService
from app.services.citation_service import fetch_chat_trailer_events
from app.services.persona_service import get_persona_for_chatbot
from app.services.pii_filter_service import (
    StreamUnredactor,
    pii_confirmation_http_error,
    redact_messages,
)
from app.services.rag_service import (
    HayhooksMessage,
    kb_stream_target,
    stream_kb_answer,
)
from app.services.sse_format import (
    content_event,
    openai_sse_content,
    rewrite_openai_sse_chunk,
)
from app.services.stream_guard import SSE_HEADERS, stream_with_error_reporting

from .router import router
from .schemas import ChatRequest

logger = logging.getLogger(__name__)


def _content_event(content: str) -> str:
    """Build a minimal OpenAI-style SSE data line carrying a content delta.

    Used to emit any text the unredactor was still holding when the stream
    ends, so the final placeholder doesn't get dropped."""
    payload = {"choices": [{"index": 0, "delta": {"content": content}}]}
    return "data: " + json.dumps(payload, ensure_ascii=False)


@router.post("/chatbots/{chatbot_id}/chat/stream")
@limiter.limit("30/minute")
async def chat_with_chatbot_stream(
    request: Request,
    chatbot_id: UUID,
    req: ChatRequest,
    session: SessionDep,
    user: OptionalUserDep,
) -> StreamingResponse:
    """Stream chat with a chatbot."""
    chatbot_repo = ChatbotRepository(session)
    kb_repo = KnowledgeBaseRepository(session)

    chatbot = chatbot_repo.get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.check_can_chat(chatbot, user, req.password)

    # Owners and platform admins can request an extra `debug_chunks` SSE event
    # exposing the exact chunks retrieved for the answer (debugging retrieval
    # quality). Opt-in via req.debug, only the editor preview window sets it, so
    # the public chat page never surfaces it even for owners/admins.
    can_debug_chunks = bool(
        req.debug
        and user
        and (chatbot.owner_id == user.id or UserRepository(session).is_admin(user))
    )

    kb = ensure_chatbot_ready(session, chatbot)

    messages: list[HayhooksMessage] = [
        {"role": m.role, "content": m.content} for m in req.messages
    ]

    # With the PII filter on, the messages are redacted before anything is
    # streamed, so a new message with personal data can be refused with a 409
    # asking the user to mask or keep it. Placeholders in the LLM's answer are
    # then swapped back to the user's original text.
    pii_enabled = bool(getattr(chatbot, "pii_filter_enabled", False))
    pii_map: dict[str, str] = {}
    # The new message as the LLM receives it, when the filter changed it.
    sent_content: str | None = None
    if pii_enabled:
        redacted = await redact_messages(
            messages, [m.pii_choice or PiiChoice.MASK for m in req.messages]
        )
        # Only the new message is asked about: earlier ones carry their answer.
        new_message_to_confirm = redacted.to_confirm[-1] if req.messages else []
        if (
            req.messages
            and req.messages[-1].pii_choice is None
            and new_message_to_confirm
        ):
            raise pii_confirmation_http_error(new_message_to_confirm)
        messages, pii_map = redacted.messages, redacted.mapping
        if req.messages and messages[-1]["content"] != req.messages[-1].content:
            sent_content = messages[-1]["content"]
        if pii_map:
            # Log placeholder keys only
            logger.info(
                "PII filter: redacted %d placeholder(s), sent %s to the LLM",
                len(pii_map),
                sorted(pii_map),
            )

    chatbot_repo.increment_chat_request_count(chatbot.id)

    try:
        source_doc_token = f"alice-{uuid4()}"

        async def stream_response() -> AsyncIterator[bytes]:
            collected_text: list[str] = []
            # Sent first, so the user's bubble shows what the AI received.
            if sent_content is not None:
                yield (
                    "data: " + json.dumps({"sent_content": sent_content}) + "\n"
                ).encode()
            unredactor = StreamUnredactor(pii_map)
            stream_generator = chat_with_knowledgebase_stream(
                # roles/keys validated in the loop above, safe to narrow
                messages=cast(list[HayhooksMessage], req.messages),
                knowledgebase_id=str(chatbot.knowledge_base_id),
                chatbot=chatbot,
                session=session,
                source_doc_token=source_doc_token,
                pii_unredact_map=pii_map if pii_enabled else None,
            )
            async for chunk in stream_generator:
                if not chunk:
                    continue
                text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

                if not pii_enabled:
                    # Fast path: collect content tokens for citations, pass through.
                    collected_text.append(openai_sse_content(text))
                    yield chunk
                    continue

                # PII path: rewrite each content delta through the unredactor.
                out = ""
                for raw_line in text.split("\n"):
                    line = raw_line.strip()
                    if not line:
                        continue
                    if not line.startswith("data:"):
                        out += raw_line + "\n"
                        continue
                    payload = line[len("data:") :].strip()
                    if payload == "[DONE]":
                        tail = unredactor.flush()
                        if tail:
                            collected_text.append(tail)
                            out += _content_event(tail) + "\n"
                        out += "data: [DONE]\n"
                        continue
                    try:
                        parsed = json.loads(payload)
                        delta = parsed.get("choices", [{}])[0].get("delta", {})
                        content = delta.get("content", "")
                    except (json.JSONDecodeError, IndexError):
                        out += raw_line + "\n"
                        continue
                    if content:
                        emitted = unredactor.feed(content)
                        delta["content"] = emitted
                        collected_text.append(emitted)
                        out += "data: " + json.dumps(parsed, ensure_ascii=False) + "\n"
                    else:
                        out += raw_line + "\n"
                if out:
                    yield out.encode("utf-8")

            # If the upstream ended without a [DONE], flush any held placeholder.
            tail = unredactor.flush()
            if tail:
                collected_text.append(tail)
                yield (_content_event(tail) + "\n").encode("utf-8")

            if pii_enabled and unredactor.restored:
                # Log placeholder keys only
                logger.info(
                    "PII unredaction: restored %d placeholder(s) in response %s",
                    len(unredactor.restored),
                    sorted(unredactor.restored),
                )

            response_text = "".join(collected_text)
            for event in await fetch_chat_trailer_events(
                source_doc_token,
                response_text,
                include_debug_chunks=can_debug_chunks,
            ):
                yield event

        return StreamingResponse(
            stream_with_error_reporting(
                stream_response(), f"chat stream (chatbot={chatbot_id})"
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    except Exception as e:
        logger.error(f"Error streaming chat for chatbot {chatbot_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error")
