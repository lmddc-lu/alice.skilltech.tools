"""Student endpoints. No account.

Students open one join page and type an access code; the entry endpoints
resolve it to a room and set the room cookie. The room's own endpoints are
then reached by its join code.

- ``GET  /rooms/entry/{access_code}``: what a code leads to, before entering
- ``POST /rooms/entry``: enter (or re-enter) and receive the room cookie
- ``GET  /rooms/{join_code}``: the room page header, and whether this browser
  holds the room
- ``GET  /rooms/{join_code}/messages``: the transcript, for reload and resync
- ``GET  /rooms/{join_code}/files/{file_id}/preview``: a cited file
- ``POST /rooms/{join_code}/chat/stream``: one turn with the chatbot

Refusals carry ``{"code": RoomAccessErrorCode}`` and are never 401.
A whole class shares one network address, so the room endpoints' rate limits
key on the room code. The entry endpoints key on the client address, since
the code is what a guesser varies, with limits sized for a class entering at
once.
"""

import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlmodel import Session

from app.api_v2.deps import SessionDep
from app.api_v2.file_streaming import stream_uploaded_file
from app.api_v2.routes.chatbots.files import _get_previewable_linked_file
from app.core.config import settings
from app.core.db import engine
from app.core.rate_limit import limiter
from app.models.enums import (
    ChatEndpoint,
    FlagCategory,
    PiiChoice,
    RoomAccessErrorCode,
    RoomMessageRole,
    SupervisedEventKind,
    SupervisedSessionStatus,
)
from app.models.tables import RoomFlag, SessionRoom, SupervisedSession
from app.repositories.chatbot import ChatbotRepository
from app.repositories.supervised import SessionRoomRepository, TranscriptPurgedError
from app.services.chat_error_service import record_chat_completion_errors
from app.services.chat_preflight import ensure_chatbot_ready
from app.services.chatbot_service import ChatbotService
from app.services.citation_service import fetch_chat_trailer_events
from app.services.persona_service import get_persona_for_chatbot
from app.services.pii_filter_service import (
    PII_DETECTOR_NAME,
    RedactedText,
    pii_confirmation_http_error,
    redact_text_with_entities,
)
from app.services.rag_service import kb_stream_target, stream_kb_answer
from app.services.room_auth import (
    issue_room_token,
    room_cookie_path,
    set_room_cookie,
)
from app.services.sse_format import openai_sse_content
from app.services.stream_guard import SSE_HEADERS, stream_with_error_reporting
from app.services.supervised_events import publish_room_event
from app.services.supervised_service import (
    RoomAccessError,
    assert_room_accepts_messages,
    assert_room_joinable,
    build_flag_details,
    build_room_llm_messages,
    build_supervised_system_prompt,
    effective_opening_question,
    effective_session_status,
    generate_binding_nonce,
    open_room_candidates,
    severity_for_entity_types,
)

from .deps import (
    EventBusDep,
    RoomBoundDep,
    RoomPublicDep,
    held_entry_room,
    holds_room_binding,
    load_entry_target,
    room_access_http_error,
)
from .presenters import message_to_out, room_entry_info, room_public_info
from .router import router
from .schemas import (
    RoomChatRequest,
    RoomEntryInfo,
    RoomEntryRequest,
    RoomMessageOut,
    RoomPublicInfo,
    StudentFlagNotice,
)

logger = logging.getLogger(__name__)

TRANSCRIPT_PAGE_LIMIT = 1000
# how many of the teacher's latest messages the system prompt repeats
TEACHER_NOTES_IN_PROMPT = 5
# the room cookie outlives the session a little so the closing notice still
# reaches a student who reloads after the end
ROOM_COOKIE_GRACE = timedelta(hours=1)


def _room_code_key(request: Request) -> str:
    return str(request.path_params.get("join_code", ""))


@router.get("/rooms/{join_code}")
@limiter.limit("60/minute")
def get_room_info(
    request: Request, join_code: str, ctx: RoomPublicDep
) -> RoomPublicInfo:
    """The room page header: title, branding, status, and whether this
    browser holds the room."""
    return room_public_info(
        ctx.room,
        ctx.session,
        ctx.chatbot,
        datetime.now(UTC),
        holds_room_binding(request, ctx.room),
    )


@router.get("/rooms/entry/{access_code}")
@limiter.limit("60/minute")
def get_room_entry(request: Request, access_code: str, db: SessionDep) -> RoomEntryInfo:
    """What a typed code leads to, shown before entering, and whether this
    browser already holds a room for it."""
    target = load_entry_target(access_code, db)
    if effective_session_status(target.session, datetime.now(UTC)) == (
        SupervisedSessionStatus.ENDED
    ):
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.SESSION_ENDED, 410)
        )
    return room_entry_info(
        target.session, target.room, target.chatbot, held_entry_room(request, target)
    )


def _claim_named_room(
    rooms: SessionRoomRepository,
    room: SessionRoom,
    session_row: SupervisedSession,
    now: datetime,
) -> SessionRoom:
    assert_room_joinable(room, session_row, now, False)
    if not rooms.claim(room, generate_binding_nonce(), None, now):
        raise RoomAccessError(RoomAccessErrorCode.ROOM_FULL, 409)
    return room


def _claim_open_room(
    rooms: SessionRoomRepository,
    session_row: SupervisedSession,
    pseudonym: str | None,
    now: datetime,
) -> SessionRoom:
    """Give the student a free room, trying the candidates in order until one
    is claimed: classmates entering at the same moment race for the same
    rooms, so a candidate a classmate took since the list was read is skipped.
    A room the student gets back keeps its name as first typed."""
    if effective_session_status(session_row, now) == SupervisedSessionStatus.ENDED:
        raise RoomAccessError(RoomAccessErrorCode.SESSION_ENDED, 410)
    if pseudonym is None or not pseudonym.strip():
        raise RoomAccessError(RoomAccessErrorCode.PSEUDONYM_REQUIRED, 422)
    name = pseudonym.strip()
    for candidate in open_room_candidates(session_row.rooms, name):
        # A lost claim commits, which reloads every candidate from the
        # database: one taken in the meantime now shows its new binding.
        if candidate.binding_nonce is not None:
            continue
        assert_room_joinable(candidate, session_row, now, False)
        if rooms.claim(
            candidate, generate_binding_nonce(), candidate.name or name, now
        ):
            return candidate
    raise RoomAccessError(RoomAccessErrorCode.SESSION_FULL, 409)


@router.post("/rooms/entry")
@limiter.limit("60/minute")
async def enter_room(
    request: Request,
    response: Response,
    body: RoomEntryRequest,
    db: SessionDep,
    bus: EventBusDep,
) -> RoomPublicInfo:
    """Enter the room a code leads to and receive the room cookie.

    A named-mode code leads to its room; an open-mode code plus a pseudonym
    gets a free room. A browser already holding a room for the code goes back
    to it without a pseudonym and gets a refreshed cookie. Refusals, in
    order: ended, closed or paused, room already taken, missing pseudonym,
    no free room left."""
    now = datetime.now(UTC)
    target = load_entry_target(body.access_code, db)
    session_row = target.session
    rooms = SessionRoomRepository(db)
    held = held_entry_room(request, target)
    try:
        if held is not None:
            assert_room_joinable(held, session_row, now, True)
            room = held
        elif target.room is not None:
            room = _claim_named_room(rooms, target.room, session_row, now)
        else:
            room = _claim_open_room(rooms, session_row, body.pseudonym, now)
    except RoomAccessError as error:
        raise room_access_http_error(error) from error

    if held is None:
        await publish_room_event(
            bus, SupervisedEventKind.ROOM, session_row.id, room.id, None, None
        )
        # The session's opening question (or the chatbot's) opens a fresh
        # transcript; stored like any answer so the student, the teacher and
        # the LLM history all see it.
        opening_question = effective_opening_question(
            session_row, target.chatbot, body.language
        )
        if opening_question and room.message_count == 0:
            opener = rooms.append_message(
                room.id, RoomMessageRole.ASSISTANT, opening_question, now
            )
            await publish_room_event(
                bus,
                SupervisedEventKind.MESSAGE,
                session_row.id,
                room.id,
                opener.id,
                opener.seq,
            )

    assert room.binding_nonce is not None
    expires_at = session_row.ends_at + ROOM_COOKIE_GRACE
    set_room_cookie(
        response,
        room.join_code,
        issue_room_token(room.id, room.binding_nonce, now, expires_at),
        expires_at,
        room_cookie_path(settings.API_V2_STR),
        settings.ENVIRONMENT != "local",
    )
    return room_public_info(room, session_row, target.chatbot, now, True)


@router.get("/rooms/{join_code}/messages")
@limiter.limit("60/minute", key_func=_room_code_key)
def list_room_messages_for_student(
    request: Request,
    join_code: str,
    ctx: RoomBoundDep,
    db: SessionDep,
    after_seq: int = Query(default=0, ge=0),
) -> list[RoomMessageOut]:
    """The room's transcript from ``after_seq`` on, for reloads and resyncs."""
    messages = SessionRoomRepository(db).list_messages(
        ctx.room.id, after_seq, TRANSCRIPT_PAGE_LIMIT
    )
    return [message_to_out(m) for m in messages]


@router.get("/rooms/{join_code}/files/{file_id}/preview")
@limiter.limit("60/minute", key_func=_room_code_key)
def preview_room_file(
    request: Request,
    join_code: str,
    file_id: UUID,
    ctx: RoomBoundDep,
    db: SessionDep,
) -> StreamingResponse:
    """A cited file, under the room cookie (the chatbot preview URL sits
    outside the cookie's path)."""
    if ctx.chatbot is None:
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.CHATBOT_UNAVAILABLE, 409)
        )
    uploaded_file = _get_previewable_linked_file(
        db, ChatbotService(db), ctx.chatbot, file_id
    )
    return stream_uploaded_file(uploaded_file)


async def _redact_student_message(content: str, choice: PiiChoice) -> RedactedText:
    try:
        return await redact_text_with_entities(content, choice)
    except HTTPException as error:
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.PII_FILTER_UNAVAILABLE, 502)
        ) from error


def _flag_notice_line(flag: RoomFlag, message_seq: int) -> bytes:
    notice = StudentFlagNotice(
        category=FlagCategory(flag.category), message_seq=message_seq
    )
    return (
        "data: " + json.dumps({"flag": notice.model_dump(mode="json")}) + "\n"
    ).encode()


@router.post("/rooms/{join_code}/chat/stream")
@limiter.limit("20/minute", key_func=_room_code_key)
async def room_chat_stream(
    request: Request,
    join_code: str,
    body: RoomChatRequest,
    ctx: RoomBoundDep,
    db: SessionDep,
    bus: EventBusDep,
) -> StreamingResponse:
    """One student turn. The message is redacted before anything else sees
    it (as the student chose, after a 409 asking them), stored as the LLM
    receives it, flagged when personal data was found, answered from the
    room's server-side history, and the answer is streamed and stored as the
    LLM wrote it, placeholders included, so the student sees exactly what the
    LLM saw."""
    now = datetime.now(UTC)
    room, session_row = ctx.room, ctx.session
    try:
        assert_room_accepts_messages(room, session_row, now)
    except RoomAccessError as error:
        raise room_access_http_error(error) from error
    if ctx.chatbot is None or not ctx.chatbot.enabled:
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.CHATBOT_UNAVAILABLE, 409)
        )
    chatbot = ctx.chatbot
    kb = ensure_chatbot_ready(db, chatbot)

    # A message with personal data is refused until the student chose to mask
    # or keep it. What is stored is what the LLM receives; the flag reports
    # every detection whatever the choice.
    redaction = await _redact_student_message(
        body.content, body.pii_choice or PiiChoice.MASK
    )
    if body.pii_choice is None and redaction.to_confirm:
        raise pii_confirmation_http_error(redaction.to_confirm)

    rooms = SessionRoomRepository(db)
    try:
        student_message = rooms.append_message(
            room.id, RoomMessageRole.STUDENT, redaction.text, now
        )
    except TranscriptPurgedError as error:
        raise room_access_http_error(
            RoomAccessError(RoomAccessErrorCode.ROOM_CLOSED, 409)
        ) from error
    await publish_room_event(
        bus,
        SupervisedEventKind.MESSAGE,
        session_row.id,
        room.id,
        student_message.id,
        student_message.seq,
    )

    flag: RoomFlag | None = None
    if redaction.entities:
        flag = rooms.add_flag(
            room,
            student_message.id,
            FlagCategory.PERSONAL_DATA,
            severity_for_entity_types(frozenset(e.type for e in redaction.entities)),
            PII_DETECTOR_NAME,
            build_flag_details(redaction.entities),
            now,
        )
        await publish_room_event(
            bus, SupervisedEventKind.FLAG, session_row.id, room.id, flag.id, None
        )

    history = rooms.list_recent_messages(
        room.id, settings.SUPERVISED_HISTORY_MAX_MESSAGES
    )
    llm_messages = build_room_llm_messages(history)
    system_prompt = build_supervised_system_prompt(
        get_persona_for_chatbot(chatbot),
        [m for m in history if m.role == RoomMessageRole.TEACHER],
        TEACHER_NOTES_IN_PROMPT,
        room.name,
    )
    ChatbotRepository(db).increment_chat_request_count(chatbot.id)

    # Everything the stream needs is read now: the request session closes
    # when this function returns, before the answer streams.
    source_doc_token = f"alice-{uuid4()}"
    room_id: UUID = room.id
    session_id: UUID = session_row.id
    cite_sources = bool(chatbot.cite_sources)
    target = kb_stream_target(db, kb)
    flag_line = (
        _flag_notice_line(flag, student_message.seq) if flag is not None else None
    )

    async def stream() -> AsyncIterator[bytes]:
        contents: list[str] = []
        if flag_line is not None:
            yield flag_line

        async for chunk in stream_kb_answer(
            llm_messages, target, system_prompt, source_doc_token, cite_sources
        ):
            if not chunk:
                continue
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            contents.append(openai_sse_content(text))
            yield text.encode("utf-8")

        answer = "".join(contents)
        if answer:
            # A fresh session: the request session may be mid-transaction and
            # the room may have been closed and purged while we streamed.
            with Session(engine) as fresh:
                try:
                    assistant_message = SessionRoomRepository(fresh).append_message(
                        room_id, RoomMessageRole.ASSISTANT, answer, datetime.now(UTC)
                    )
                except TranscriptPurgedError:
                    logger.warning(
                        "Assistant answer dropped: room purged during the stream",
                        extra={"room_id": str(room_id)},
                    )
                    assistant_message = None
            if assistant_message is not None:
                await publish_room_event(
                    bus,
                    SupervisedEventKind.MESSAGE,
                    session_id,
                    room_id,
                    assistant_message.id,
                    assistant_message.seq,
                )

        for event in await fetch_chat_trailer_events(
            source_doc_token, answer, include_debug_chunks=False
        ):
            yield event

    return StreamingResponse(
        stream_with_error_reporting(
            record_chat_completion_errors(stream(), chatbot.id, ChatEndpoint.ROOM),
            f"room chat stream (room={room_id})",
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
