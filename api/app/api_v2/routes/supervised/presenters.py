"""ORM rows to API models. Pure functions; presence comes in as an argument."""

from datetime import datetime
from uuid import UUID

from app.core.config import settings
from app.core.storage import build_chatbot_avatar_url
from app.models.enums import (
    ChatbotPersonaType,
    FlagCategory,
    FlagSeverity,
    InterfaceLanguage,
    OpeningQuestionSource,
    RoomMessageRole,
    RoomSummaryErrorCode,
    RoomSummaryStatus,
    SessionIdentificationMode,
    SessionRoomStatus,
)
from app.models.tables import (
    Chatbot,
    RoomFlag,
    RoomMessage,
    SessionRoom,
    SupervisedSession,
)
from app.repositories.supervised import RoomHighlights
from app.services.chatbot_service import (
    build_chatbot_branding,
    parse_opening_question,
    parse_prompt_suggestions,
)
from app.services.summary_service import parse_room_summary
from app.services.supervised_service import (
    build_entry_url,
    effective_prompt_suggestions,
    effective_session_status,
    parse_flag_details,
)

from .schemas import (
    RoomEntryInfo,
    RoomFlagOut,
    RoomMessageOut,
    RoomOut,
    RoomPublicInfo,
    SessionWelcome,
    SupervisedSessionDetail,
    SupervisedSessionSummary,
)


def message_to_out(message: RoomMessage) -> RoomMessageOut:
    return RoomMessageOut(
        id=message.id,
        seq=message.seq,
        role=RoomMessageRole(message.role),
        content=message.content,
        created_at=message.created_at,
    )


def flag_to_out(flag: RoomFlag, message_seq: int | None) -> RoomFlagOut:
    return RoomFlagOut(
        id=flag.id,
        message_id=flag.message_id,
        message_seq=message_seq,
        category=FlagCategory(flag.category),
        severity=FlagSeverity(flag.severity),
        detector=flag.detector,
        entities=parse_flag_details(flag.details),
        created_at=flag.created_at,
        dismissed_at=flag.dismissed_at,
    )


def room_to_out(
    room: SessionRoom, connected: bool, highlights: RoomHighlights
) -> RoomOut:
    return RoomOut(
        id=room.id,
        position=room.position,
        name=room.name,
        join_code=room.join_code,
        access_code=room.access_code,
        status=SessionRoomStatus(room.status),
        bound=room.binding_nonce is not None,
        bound_at=room.bound_at,
        connected=connected,
        message_count=room.message_count,
        last_activity_at=room.last_activity_at,
        flag_count=room.flag_count,
        max_flag_severity=(
            FlagSeverity(room.max_flag_severity)
            if room.max_flag_severity is not None
            else None
        ),
        closed_at=room.closed_at,
        summary_status=RoomSummaryStatus(room.summary_status),
        summary=(
            parse_room_summary(room.summary) if room.summary is not None else None
        ),
        summary_error_code=(
            RoomSummaryErrorCode(room.summary_error_code)
            if room.summary_error_code is not None
            else None
        ),
        summary_generated_at=room.summary_generated_at,
        transcript_deleted_at=room.transcript_deleted_at,
        latest_flag=(
            flag_to_out(highlights.latest_flag, highlights.latest_flag_seq)
            if highlights.latest_flag is not None
            else None
        ),
        last_student_message=(
            message_to_out(highlights.last_student_message)
            if highlights.last_student_message is not None
            else None
        ),
    )


def session_to_summary(
    session: SupervisedSession,
    rooms: list[SessionRoom],
    now: datetime,
    chatbot: Chatbot | None = None,
) -> SupervisedSessionSummary:
    """``chatbot`` (None when deleted or not loaded) fills the avatar fields."""
    return SupervisedSessionSummary(
        id=session.id,
        chatbot_id=session.chatbot_id,
        chatbot_name=session.chatbot_name,
        chatbot_avatar_url=(
            build_chatbot_avatar_url(chatbot.id, chatbot.avatar_storage_path)
            if chatbot is not None
            else None
        ),
        chatbot_persona_type=(
            ChatbotPersonaType(chatbot.persona_type) if chatbot is not None else None
        ),
        title=session.title,
        identification_mode=SessionIdentificationMode(session.identification_mode),
        language=InterfaceLanguage(session.language),
        status=effective_session_status(session, now),
        created_at=session.created_at,
        ends_at=session.ends_at,
        ended_at=session.ended_at,
        room_count=len(rooms),
        bound_room_count=sum(1 for r in rooms if r.binding_nonce is not None),
        flagged_room_count=sum(1 for r in rooms if r.flag_count > 0),
    )


def session_welcome(session: SupervisedSession) -> SessionWelcome:
    return SessionWelcome(
        prompt_suggestions=(
            parse_prompt_suggestions(session.prompt_suggestions)
            if session.prompt_suggestions is not None
            else None
        ),
        opening_question_source=OpeningQuestionSource(session.opening_question_source),
        opening_question=(
            parse_opening_question(session.opening_question)
            if session.opening_question is not None
            else None
        ),
    )


def session_to_detail(
    session: SupervisedSession,
    rooms: list[SessionRoom],
    connected_room_ids: set[UUID],
    highlights: dict[UUID, RoomHighlights],
    now: datetime,
    chatbot: Chatbot | None = None,
) -> SupervisedSessionDetail:
    summary = session_to_summary(session, rooms, now, chatbot)
    return SupervisedSessionDetail(
        **summary.model_dump(),
        join_url=build_entry_url(settings.FRONTEND_HOST),
        access_code=session.access_code,
        welcome=session_welcome(session),
        rooms=[
            room_to_out(r, r.id in connected_room_ids, highlights[r.id]) for r in rooms
        ],
    )


def room_public_info(
    room: SessionRoom,
    session: SupervisedSession,
    chatbot: Chatbot | None,
    now: datetime,
    bound_here: bool,
) -> RoomPublicInfo:
    """The chatbot may have been deleted since the session was created; the
    session keeps its name and has no branding."""
    return RoomPublicInfo(
        join_code=room.join_code,
        session_title=session.title,
        chatbot_name=session.chatbot_name,
        branding=build_chatbot_branding(chatbot) if chatbot is not None else None,
        prompt_suggestions=effective_prompt_suggestions(session, chatbot),
        room_name=room.name,
        identification_mode=SessionIdentificationMode(session.identification_mode),
        status=SessionRoomStatus(room.status),
        session_status=effective_session_status(session, now),
        ends_at=session.ends_at,
        bound_here=bound_here,
    )


def room_entry_info(
    session: SupervisedSession,
    named_room: SessionRoom | None,
    chatbot: Chatbot | None,
    held_room: SessionRoom | None,
) -> RoomEntryInfo:
    """``named_room`` is the room a named-mode code leads to (None for an
    open-session code); ``held_room`` the room this browser already holds."""
    return RoomEntryInfo(
        session_title=session.title,
        chatbot_name=session.chatbot_name,
        branding=build_chatbot_branding(chatbot) if chatbot is not None else None,
        identification_mode=SessionIdentificationMode(session.identification_mode),
        room_name=named_room.name if named_room is not None else None,
        ends_at=session.ends_at,
        requires_pseudonym=(
            session.identification_mode == SessionIdentificationMode.OPEN
        ),
        held_join_code=held_room.join_code if held_room is not None else None,
    )
