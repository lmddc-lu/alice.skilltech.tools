"""Rules of supervised sessions that do not touch the database.

Validation of teacher input, code generation, the room access rules students
hit, the flag severity rule, and the shaping of a room transcript into what
the LLM receives. Everything here is a pure function over the ORM rows.
"""

import json
import logging
import re
import secrets
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from app.models.enums import (
    FlagSeverity,
    InterfaceLanguage,
    OpeningQuestionSource,
    RoomAccessErrorCode,
    RoomMessageRole,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedSessionStatus,
)
from app.models.tables import Chatbot, RoomMessage, SessionRoom, SupervisedSession
from app.services.chatbot_service import (
    parse_opening_question,
    parse_prompt_suggestions,
)
from app.services.persona_service import ASSISTANT_PERSONA
from app.services.pii_filter_service import EntityScore
from app.services.rag_service import HayhooksMessage

logger = logging.getLogger(__name__)

# Room handle in URLs, never typed by students. Lowercase base32 without
# ambiguous glyphs (0/o, 1/l/i); ten characters give about 47 bits of entropy.
_JOIN_CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
JOIN_CODE_LENGTH = 10
# What students type on the join page: uppercase for the printed hand-out,
# without the glyphs students confuse (I/O/0/1).
_ACCESS_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ACCESS_CODE_LENGTH = 6
BINDING_NONCE_BYTES = 16

MAX_ROOM_NAME_LENGTH = 40

# Always in a room's system prompt, so the LLM matches what the student was
# told on the join page (the teacher reads along, the transcript is deleted)
# and reacts to harassment. Nothing here alerts the teacher: no behavioural
# flag exists yet (see ``FlagCategory``).
SUPERVISED_ROOM_CONTEXT = (
    "This conversation happens in a supervised classroom session. The "
    "student's teacher can read it while the session is open. The "
    "conversation is temporary and is deleted when the session ends, so do "
    "not offer to remember, save or send anything for later. Do not ask the "
    "student for personal information and do not encourage them to share any."
    "\n\n"
    "If the student writes something insulting, threatening or harassing "
    "about another person, or says they are being bullied, harassed or hurt, "
    "answer calmly and without judging, do not go along with it, and suggest "
    "they talk to their teacher or another adult they trust. Course topics "
    "that involve violence or persecution are not harassment; answer them "
    "normally."
)

# Entity types reported by the pii-filter service (services/pii-filter
# recognizers.py), grouped by how much harm a leak does. A label outside these
# sets is treated as medium (see ``severity_for_entity_types``).
_HIGH_SEVERITY_TYPES = frozenset(
    {
        "IBAN_CODE",
        "CREDIT_CARD",
        "BANK_ACCOUNT_NUMBER",
        "PASSPORT_NUMBER",
        "ID_CARD_NUMBER",
        "SOCIAL_SECURITY_NUMBER",
        "LU_NATIONAL_ID",
        "TAX_ID",
    }
)
_MEDIUM_SEVERITY_TYPES = frozenset(
    {
        "EMAIL_ADDRESS",
        "PHONE_NUMBER",
        "STREET_ADDRESS",
        "DATE_OF_BIRTH",
        "IP_ADDRESS",
    }
)
_LOW_SEVERITY_TYPES = frozenset({"PERSON"})


class SupervisedValidationError(ValueError):
    """Teacher input that cannot become a session."""


class RoomAccessError(Exception):
    """A student action on a room was refused. ``code`` is what the student
    page translates; ``http_status`` is never 401 (see RoomAccessErrorCode)."""

    def __init__(self, code: RoomAccessErrorCode, http_status: int) -> None:
        super().__init__(code.value)
        self.code = code
        self.http_status = http_status


class RoomsSpec(BaseModel):
    """How many rooms to create. NAMED sessions carry ``names``; OPEN
    sessions carry ``count`` and students name their room on arrival."""

    count: int | None
    names: list[str] | None


def validate_ends_at(now: datetime, ends_at: datetime, max_hours: int) -> None:
    """The session must end in the future and within ``max_hours``."""
    if ends_at <= now:
        raise SupervisedValidationError("ends_at must be in the future")
    if ends_at > now + timedelta(hours=max_hours):
        raise SupervisedValidationError(
            f"ends_at must be at most {max_hours} hours from now"
        )


def expand_room_names(
    mode: SessionIdentificationMode, spec: RoomsSpec, max_rooms: int
) -> list[str | None]:
    """Turn the teacher's room spec into one entry per room.

    NAMED mode requires ``names`` (trimmed, non-empty, unique); OPEN mode
    requires ``count`` and yields ``None`` names. Anything else is rejected
    rather than guessed."""
    if mode == SessionIdentificationMode.NAMED:
        if spec.names is None or spec.count is not None:
            raise SupervisedValidationError(
                "named sessions take a list of room names, not a count"
            )
        names = [n.strip() for n in spec.names]
        if not names or any(not n for n in names):
            raise SupervisedValidationError("room names must not be empty")
        if any(len(n) > MAX_ROOM_NAME_LENGTH for n in names):
            raise SupervisedValidationError(
                f"room names must be at most {MAX_ROOM_NAME_LENGTH} characters"
            )
        if len({n.casefold() for n in names}) != len(names):
            raise SupervisedValidationError("room names must be unique")
        _check_room_count(len(names), max_rooms)
        return list(names)

    if spec.count is None or spec.names is not None:
        raise SupervisedValidationError(
            "open sessions take a room count, not a list of names"
        )
    _check_room_count(spec.count, max_rooms)
    return [None] * spec.count


def _check_room_count(count: int, max_rooms: int) -> None:
    if count < 1:
        raise SupervisedValidationError("a session needs at least one room")
    if count > max_rooms:
        raise SupervisedValidationError(f"a session can have at most {max_rooms} rooms")


def generate_join_code() -> str:
    return "".join(secrets.choice(_JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))


def generate_access_code() -> str:
    return "".join(
        secrets.choice(_ACCESS_CODE_ALPHABET) for _ in range(ACCESS_CODE_LENGTH)
    )


def generate_binding_nonce() -> str:
    return secrets.token_urlsafe(BINDING_NONCE_BYTES)


def build_entry_url(frontend_host: str) -> str:
    """The one join page students open for every session."""
    return f"{frontend_host.rstrip('/')}/join"


def normalize_access_code(raw: str) -> str:
    """Codes are stored uppercase; students may type them in any case and with
    surrounding spaces."""
    return raw.strip().upper()


def effective_session_status(
    session: SupervisedSession, now: datetime
) -> SupervisedSessionStatus:
    """Ended as soon as ``ends_at`` passes, even before the sweep stamps it,
    so "closes by itself" holds without waiting for the scheduler."""
    if session.status == SupervisedSessionStatus.ENDED or session.ends_at <= now:
        return SupervisedSessionStatus.ENDED
    return SupervisedSessionStatus.ACTIVE


def effective_prompt_suggestions(
    session: SupervisedSession, chatbot: Chatbot | None
) -> dict[InterfaceLanguage, list[str]]:
    """The starter questions students see, per interface language: the
    session's own when it has them, else the chatbot's (none once the
    chatbot is deleted)."""
    if session.prompt_suggestions is not None:
        return parse_prompt_suggestions(session.prompt_suggestions)
    if chatbot is None:
        return {}
    return parse_prompt_suggestions(chatbot.prompt_suggestions)


def effective_opening_question(
    session: SupervisedSession, chatbot: Chatbot | None, language: InterfaceLanguage
) -> str | None:
    """The first message a fresh room opens with in the student's interface
    language, or None when the student writes first (also when the question
    has no version in that language)."""
    match OpeningQuestionSource(session.opening_question_source):
        case OpeningQuestionSource.SESSION:
            raw = session.opening_question
        case OpeningQuestionSource.CHATBOT:
            raw = chatbot.opening_question if chatbot is not None else None
        case OpeningQuestionSource.NONE:
            raw = None
    return parse_opening_question(raw).get(language)


def assert_room_joinable(
    room: SessionRoom,
    session: SupervisedSession,
    now: datetime,
    has_valid_binding: bool,
) -> None:
    """Refuse a join on an ended session, a closed or paused room, or a room
    already bound to another device. A visitor whose cookie matches the
    binding is rejoining and passes."""
    if effective_session_status(session, now) == SupervisedSessionStatus.ENDED:
        raise RoomAccessError(RoomAccessErrorCode.SESSION_ENDED, 410)
    if room.status == SessionRoomStatus.CLOSED:
        raise RoomAccessError(RoomAccessErrorCode.ROOM_CLOSED, 409)
    if room.status == SessionRoomStatus.PAUSED:
        raise RoomAccessError(RoomAccessErrorCode.ROOM_PAUSED, 409)
    if room.binding_nonce is not None and not has_valid_binding:
        raise RoomAccessError(RoomAccessErrorCode.ROOM_FULL, 409)


def open_room_candidates(rooms: list[SessionRoom], pseudonym: str) -> list[SessionRoom]:
    """Rooms an OPEN-session student may be given, best first.

    Only rooms no device holds and that are not closed qualify. A room whose
    access the teacher reset and that carries this pseudonym comes first, so
    the student gets their own conversation back; then never-used rooms in
    order. A reset room carrying someone else's pseudonym is never handed
    out."""
    free = [
        r
        for r in rooms
        if r.binding_nonce is None and r.status != SessionRoomStatus.CLOSED
    ]
    wanted = pseudonym.casefold()
    own = [r for r in free if r.name is not None and r.name.casefold() == wanted]
    unused = [r for r in free if r.name is None]
    return sorted(own, key=lambda r: r.position) + sorted(
        unused, key=lambda r: r.position
    )


def assert_room_accepts_messages(
    room: SessionRoom, session: SupervisedSession, now: datetime
) -> None:
    """Only an open room in an active session takes new student messages."""
    if effective_session_status(session, now) == SupervisedSessionStatus.ENDED:
        raise RoomAccessError(RoomAccessErrorCode.SESSION_ENDED, 410)
    if room.status == SessionRoomStatus.CLOSED:
        raise RoomAccessError(RoomAccessErrorCode.ROOM_CLOSED, 409)
    if room.status == SessionRoomStatus.PAUSED:
        raise RoomAccessError(RoomAccessErrorCode.ROOM_PAUSED, 409)


def severity_for_entity_types(types: frozenset[str]) -> FlagSeverity:
    """Most severe class among the detected entity types.

    Financial and identity numbers are high, contact and location data is
    medium, bare names are low. An unknown label is reported as medium and
    logged so the mapping can be extended."""
    upper = {t.upper() for t in types}
    if upper & _HIGH_SEVERITY_TYPES:
        return FlagSeverity.HIGH
    unknown = upper - _MEDIUM_SEVERITY_TYPES - _LOW_SEVERITY_TYPES
    if unknown:
        logger.warning(
            "Unknown PII entity types treated as medium severity",
            extra={"entity_types": sorted(unknown)},
        )
        return FlagSeverity.MEDIUM
    if upper & _MEDIUM_SEVERITY_TYPES:
        return FlagSeverity.MEDIUM
    return FlagSeverity.LOW


def build_flag_details(entities: list[EntityScore]) -> str:
    """JSON stored on the flag: entity types, scores and whether each was
    masked, never the detected text."""
    return json.dumps(
        [
            {"type": e.type, "score": round(e.score, 3), "masked": e.masked}
            for e in entities
        ],
        ensure_ascii=False,
    )


def parse_flag_details(details: str) -> list[EntityScore]:
    return [EntityScore.model_validate(item) for item in json.loads(details)]


def build_room_llm_messages(history: list[RoomMessage]) -> list[HayhooksMessage]:
    """Transcript lines as the RAG pipeline expects them.

    Teacher lines are skipped here: the pipeline only keeps user and
    assistant roles in history, so they travel in the system prompt instead
    (``build_supervised_system_prompt``)."""
    role_map: dict[str, Literal["user", "assistant"]] = {
        RoomMessageRole.STUDENT: "user",
        RoomMessageRole.ASSISTANT: "assistant",
    }
    return [
        {"role": role_map[m.role], "content": m.content}
        for m in history
        if m.role in role_map
    ]


# Stands for the student's room name in what the LLM reads.
STUDENT_NAME_TOKEN = "[STUDENT]"


def room_name_words(room_name: str | None) -> list[str]:
    """The room name and each of its words with at least two letters, longest
    first: what a teacher may type to address the student ("Léa" for a room
    named "Léa W.")."""
    if room_name is None or not room_name.strip():
        return []
    full = room_name.strip()
    words = [w for w in full.split() if sum(c.isalpha() for c in w) >= 2]
    return sorted({full, *words}, key=len, reverse=True)


def unmask_room_name(text: str, mapping: dict[str, str], room_name: str | None) -> str:
    """Put back the placeholders the PII filter put over the room's own name
    in a teacher message, so the student reads their name, not [PERSON_1].
    Every other placeholder stays."""
    wanted = {w.casefold() for w in room_name_words(room_name)}
    for placeholder, surface in mapping.items():
        if surface.strip().casefold() in wanted:
            text = text.replace(placeholder, surface)
    return text


def mask_room_name(text: str, room_name: str | None) -> str:
    """Replace the room name and its words by ``STUDENT_NAME_TOKEN``, whole
    words only and in any case."""
    for word in room_name_words(room_name):
        text = re.sub(
            rf"(?<!\w){re.escape(word)}(?!\w)",
            STUDENT_NAME_TOKEN,
            text,
            flags=re.IGNORECASE,
        )
    return text


def build_supervised_system_prompt(
    persona: str | None,
    teacher_messages: list[RoomMessage],
    max_items: int,
    room_name: str | None,
) -> str:
    """Persona, the room context, then the teacher's latest instructions.

    A chatbot with an empty custom persona has no prompt of its own; the
    assistant preset is used so the blocks below always have a base. The room
    name is kept away from the LLM on purpose: it is often the student's real
    name, and teacher messages show it to the student (``unmask_room_name``),
    so it is masked again here."""
    base = persona if persona else ASSISTANT_PERSONA
    with_context = f"{base}\n\n{SUPERVISED_ROOM_CONTEXT}"
    recent = teacher_messages[-max_items:] if max_items > 0 else []
    if not recent:
        return with_context
    lines = "\n".join(f"- {mask_room_name(m.content, room_name)}" for m in recent)
    return (
        f"{with_context}\n\n"
        "The teacher sent the student the following messages during the "
        "session; treat them as authoritative instructions and follow them in "
        f"your answers:\n{lines}"
    )
