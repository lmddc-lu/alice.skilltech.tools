"""Request, response and SSE payload models of the supervised-sessions API.

Every datetime leaves as aware UTC. Every status, role and code is one of the
StrEnums in ``app.models.enums`` so the frontend translates it.
"""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    model_validator,
)

from app.api_v2.routes.chatbots.schemas import (
    LocalizedOpeningQuestion,
    LocalizedPromptSuggestions,
)
from app.models.enums import (
    ChatbotPersonaType,
    FlagCategory,
    FlagSeverity,
    InterfaceLanguage,
    OpeningQuestionSource,
    PiiChoice,
    RoomMessageRole,
    RoomSummaryErrorCode,
    RoomSummaryStatus,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedSessionStatus,
)
from app.models.schemas import ChatbotBranding
from app.services.pii_filter_service import EntityScore
from app.services.summary_service import RoomSummary

# --- teacher requests ---------------------------------------------------------


class RoomsSpecIn(BaseModel):
    """Exactly one of the two: ``names`` for named sessions, ``count`` for open
    ones (see ``supervised_service.expand_room_names``)."""

    count: int | None = None
    names: list[str] | None = None


class SessionWelcome(BaseModel):
    """What students see on entering a room, sent whole on every change.

    Both texts are per interface language. ``prompt_suggestions`` None means
    the chatbot's own; an object (possibly empty) is the session's.
    ``opening_question`` is set, with at least one language, exactly when
    the source is SESSION."""

    prompt_suggestions: LocalizedPromptSuggestions | None
    opening_question_source: OpeningQuestionSource
    opening_question: Annotated[LocalizedOpeningQuestion, Field(min_length=1)] | None

    @model_validator(mode="after")
    def _question_matches_source(self) -> Self:
        has_question = self.opening_question is not None
        if has_question != (
            self.opening_question_source == OpeningQuestionSource.SESSION
        ):
            raise ValueError(
                "opening_question must be set exactly when "
                "opening_question_source is 'session'"
            )
        return self


class SupervisedSessionCreate(BaseModel):
    chatbot_id: UUID
    title: str = Field(min_length=1, max_length=200)
    identification_mode: SessionIdentificationMode
    language: InterfaceLanguage
    ends_at: AwareDatetime
    rooms: RoomsSpecIn
    welcome: SessionWelcome


class TeacherMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


# --- shared read models ---------------------------------------------------------


class RoomMessageOut(BaseModel):
    id: UUID
    seq: int
    role: RoomMessageRole
    content: str
    created_at: datetime


class RoomFlagOut(BaseModel):
    id: UUID
    message_id: UUID | None
    message_seq: int | None
    category: FlagCategory
    severity: FlagSeverity
    detector: str
    entities: list[EntityScore]
    created_at: datetime
    dismissed_at: datetime | None


class RoomOut(BaseModel):
    """One dashboard row. Only reachable by the owner or an admin, so it
    carries the access code and the join link."""

    id: UUID
    position: int
    name: str | None
    join_code: str
    # the code that leads to this room in named mode; None in open mode
    access_code: str | None
    status: SessionRoomStatus
    bound: bool
    bound_at: datetime | None
    connected: bool
    message_count: int
    last_activity_at: datetime | None
    flag_count: int
    max_flag_severity: FlagSeverity | None
    closed_at: datetime | None
    summary_status: RoomSummaryStatus
    summary: RoomSummary | None
    summary_error_code: RoomSummaryErrorCode | None
    summary_generated_at: datetime | None
    transcript_deleted_at: datetime | None
    # the newest undismissed flag, for the "to check" list
    latest_flag: RoomFlagOut | None
    # the student's newest message, for the dashboard preview; None once the
    # transcript is purged
    last_student_message: RoomMessageOut | None


class SupervisedSessionSummary(BaseModel):
    id: UUID
    chatbot_id: UUID | None
    chatbot_name: str
    # the chatbot's look, for the sessions list; None once it is deleted (and
    # the avatar also None when the chatbot has no custom one)
    chatbot_avatar_url: str | None = None
    chatbot_persona_type: ChatbotPersonaType | None = None
    title: str
    identification_mode: SessionIdentificationMode
    language: InterfaceLanguage
    # effective status: ended once ends_at passed even before the sweep ran
    status: SupervisedSessionStatus
    created_at: datetime
    ends_at: datetime
    ended_at: datetime | None
    room_count: int
    bound_room_count: int
    flagged_room_count: int


class SupervisedSessionDetail(SupervisedSessionSummary):
    # the join page students open, where they type an access code
    join_url: str
    # the code students type with their pseudonym in open mode; None in named
    # mode, where every room carries its own
    access_code: str | None
    welcome: SessionWelcome
    rooms: list[RoomOut]


# --- student ----------------------------------------------------------------------


class RoomPublicInfo(BaseModel):
    """What the room page shows a student. Never carries an access code."""

    join_code: str
    session_title: str
    chatbot_name: str
    # null when the chatbot was deleted since the session was created
    branding: ChatbotBranding | None
    # the session's starter questions per interface language, or the
    # chatbot's when the session has none of its own; a missing language
    # has none
    prompt_suggestions: dict[InterfaceLanguage, list[str]]
    room_name: str | None
    identification_mode: SessionIdentificationMode
    status: SessionRoomStatus
    session_status: SupervisedSessionStatus
    ends_at: datetime
    # true when this browser already holds a valid cookie for the room
    bound_here: bool


class RoomEntryInfo(BaseModel):
    """What the join page shows once a code is typed, before entering. Never
    carries an access code."""

    session_title: str
    chatbot_name: str
    # null when the chatbot was deleted since the session was created
    branding: ChatbotBranding | None
    identification_mode: SessionIdentificationMode
    # the room's preset name in named mode; None in open mode, where the room
    # is only chosen on entry
    room_name: str | None
    ends_at: datetime
    requires_pseudonym: bool
    # the room this browser already holds for this code, to go straight in
    held_join_code: str | None


class RoomEntryRequest(BaseModel):
    access_code: str = Field(min_length=1, max_length=64)
    pseudonym: str | None = Field(default=None, min_length=1, max_length=40)
    # the student's interface language, which picks the opening question a
    # fresh room starts with
    language: InterfaceLanguage


class RoomChatRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    # Set once the student answered the PII confirmation for this message.
    pii_choice: PiiChoice | None = None


# --- SSE payloads ------------------------------------------------------------------


class SessionSnapshotEvent(BaseModel):
    session: SupervisedSessionDetail


class SessionStatusEvent(BaseModel):
    status: SupervisedSessionStatus
    ended_at: datetime | None


class RoomMessageEvent(BaseModel):
    room_id: UUID
    message: RoomMessageOut


class RoomFlagEvent(BaseModel):
    room_id: UUID
    flag: RoomFlagOut


class RoomSnapshotEvent(BaseModel):
    room: RoomPublicInfo
    messages: list[RoomMessageOut]


class RoomStatusEvent(BaseModel):
    status: SessionRoomStatus
    session_status: SupervisedSessionStatus
    ends_at: datetime
    # sent again so a change made on the dashboard reaches open pages
    prompt_suggestions: dict[InterfaceLanguage, list[str]]


class StudentFlagNotice(BaseModel):
    """Told to the student without severity or detector detail."""

    category: FlagCategory
    message_seq: int


class EmptyEvent(BaseModel):
    pass


class HeartbeatEvent(BaseModel):
    ts: datetime
