"""Tests for the pure supervised-session rules."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models.enums import (
    FlagSeverity,
    InterfaceLanguage,
    RoomAccessErrorCode,
    RoomMessageRole,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedSessionStatus,
)
from app.models.tables import RoomMessage, SessionRoom, SupervisedSession
from app.services.persona_service import ASSISTANT_PERSONA
from app.services.pii_filter_service import EntityScore
from app.services.supervised_service import (
    ACCESS_CODE_LENGTH,
    JOIN_CODE_LENGTH,
    STUDENT_NAME_TOKEN,
    SUPERVISED_ROOM_CONTEXT,
    RoomAccessError,
    RoomsSpec,
    SupervisedValidationError,
    assert_room_accepts_messages,
    assert_room_joinable,
    build_entry_url,
    build_flag_details,
    build_room_llm_messages,
    build_supervised_system_prompt,
    effective_session_status,
    expand_room_names,
    generate_access_code,
    generate_join_code,
    mask_room_name,
    normalize_access_code,
    open_room_candidates,
    parse_flag_details,
    severity_for_entity_types,
    unmask_room_name,
    validate_ends_at,
)

NOW = datetime(2026, 9, 7, 14, 0, tzinfo=UTC)


def _session(ends_in: timedelta, status: SupervisedSessionStatus) -> SupervisedSession:
    return SupervisedSession(
        owner_id=uuid.uuid4(),
        chatbot_name="Histoire",
        title="3eB",
        identification_mode=SessionIdentificationMode.OPEN,
        language=InterfaceLanguage.FR,
        status=status,
        access_code="ABC234",
        created_at=NOW,
        ends_at=NOW + ends_in,
    )


def _room(status: SessionRoomStatus, nonce: str | None) -> SessionRoom:
    return SessionRoom(
        session_id=uuid.uuid4(),
        position=1,
        join_code="abcdefghjk",
        status=status,
        binding_nonce=nonce,
    )


def _msg(role: RoomMessageRole, content: str) -> RoomMessage:
    return RoomMessage(room_id=uuid.uuid4(), seq=1, role=role, content=content)


# --- validation ---------------------------------------------------------------


def test_validate_ends_at_bounds() -> None:
    validate_ends_at(NOW, NOW + timedelta(hours=24), 24)
    with pytest.raises(SupervisedValidationError):
        validate_ends_at(NOW, NOW, 24)
    with pytest.raises(SupervisedValidationError):
        validate_ends_at(NOW, NOW + timedelta(hours=24, seconds=1), 24)


def test_expand_room_names_named_mode_trims_and_requires_unique() -> None:
    names = expand_room_names(
        SessionIdentificationMode.NAMED,
        RoomsSpec(count=None, names=[" Groupe 1 ", "Groupe 2"]),
        60,
    )
    assert names == ["Groupe 1", "Groupe 2"]
    with pytest.raises(SupervisedValidationError, match="unique"):
        expand_room_names(
            SessionIdentificationMode.NAMED,
            RoomsSpec(count=None, names=["Léa", "léa"]),
            60,
        )
    with pytest.raises(SupervisedValidationError, match="empty"):
        expand_room_names(
            SessionIdentificationMode.NAMED, RoomsSpec(count=None, names=["", "x"]), 60
        )
    with pytest.raises(SupervisedValidationError, match="list of room names"):
        expand_room_names(
            SessionIdentificationMode.NAMED, RoomsSpec(count=3, names=None), 60
        )


def test_expand_room_names_open_mode_uses_count_within_cap() -> None:
    assert expand_room_names(
        SessionIdentificationMode.OPEN, RoomsSpec(count=3, names=None), 60
    ) == [None, None, None]
    with pytest.raises(SupervisedValidationError, match="at most 2"):
        expand_room_names(
            SessionIdentificationMode.OPEN, RoomsSpec(count=3, names=None), 2
        )
    with pytest.raises(SupervisedValidationError, match="room count"):
        expand_room_names(
            SessionIdentificationMode.OPEN, RoomsSpec(count=None, names=["a"]), 60
        )


def test_generated_codes_have_expected_shape() -> None:
    join = generate_join_code()
    access = generate_access_code()
    assert len(join) == JOIN_CODE_LENGTH and join.islower()
    assert not set(join) & set("01oli")
    assert len(access) == ACCESS_CODE_LENGTH and access.isupper()
    assert not set(access) & set("01IO")
    assert build_entry_url("https://alice.example/") == "https://alice.example/join"


def test_normalize_access_code_ignores_case_and_whitespace() -> None:
    assert normalize_access_code(" abc234 ") == "ABC234"


def test_open_room_candidates_prefer_own_reset_room_then_unused() -> None:
    def room(position: int, name: str | None, nonce: str | None) -> SessionRoom:
        return SessionRoom(
            session_id=uuid.uuid4(),
            position=position,
            name=name,
            join_code=f"room{position}",
            binding_nonce=nonce,
        )

    taken = room(1, "Tom", "nonce")
    unused_late = room(5, None, None)
    unused_early = room(2, None, None)
    own_reset = room(3, "Léa", None)
    other_reset = room(4, "Mila", None)
    closed = room(6, None, None)
    closed.status = SessionRoomStatus.CLOSED

    rooms = [taken, unused_late, unused_early, own_reset, other_reset, closed]
    assert open_room_candidates(rooms, "léa") == [own_reset, unused_early, unused_late]
    assert open_room_candidates(rooms, "Zoé") == [unused_early, unused_late]


# --- access rules -------------------------------------------------------------


def test_effective_status_ends_at_ends_at() -> None:
    session = _session(timedelta(minutes=-1), SupervisedSessionStatus.ACTIVE)
    assert effective_session_status(session, NOW) == SupervisedSessionStatus.ENDED
    session = _session(timedelta(minutes=1), SupervisedSessionStatus.ACTIVE)
    assert effective_session_status(session, NOW) == SupervisedSessionStatus.ACTIVE


@pytest.mark.parametrize(
    ("ends_in", "room_status", "nonce", "has_binding", "expected"),
    [
        (
            timedelta(-1),
            SessionRoomStatus.OPEN,
            None,
            False,
            RoomAccessErrorCode.SESSION_ENDED,
        ),
        (
            timedelta(1),
            SessionRoomStatus.CLOSED,
            None,
            False,
            RoomAccessErrorCode.ROOM_CLOSED,
        ),
        (
            timedelta(1),
            SessionRoomStatus.PAUSED,
            None,
            False,
            RoomAccessErrorCode.ROOM_PAUSED,
        ),
        (
            timedelta(1),
            SessionRoomStatus.OPEN,
            "n",
            False,
            RoomAccessErrorCode.ROOM_FULL,
        ),
    ],
)
def test_assert_room_joinable_refusals(
    ends_in: timedelta,
    room_status: SessionRoomStatus,
    nonce: str | None,
    has_binding: bool,
    expected: RoomAccessErrorCode,
) -> None:
    session = _session(ends_in, SupervisedSessionStatus.ACTIVE)
    with pytest.raises(RoomAccessError) as exc:
        assert_room_joinable(_room(room_status, nonce), session, NOW, has_binding)
    assert exc.value.code == expected
    assert exc.value.http_status != 401


def test_assert_room_joinable_allows_first_join_and_rejoin() -> None:
    session = _session(timedelta(hours=1), SupervisedSessionStatus.ACTIVE)
    assert_room_joinable(_room(SessionRoomStatus.OPEN, None), session, NOW, False)
    assert_room_joinable(_room(SessionRoomStatus.OPEN, "n"), session, NOW, True)


def test_assert_room_accepts_messages_only_when_open() -> None:
    session = _session(timedelta(hours=1), SupervisedSessionStatus.ACTIVE)
    assert_room_accepts_messages(_room(SessionRoomStatus.OPEN, "n"), session, NOW)
    with pytest.raises(RoomAccessError) as exc:
        assert_room_accepts_messages(_room(SessionRoomStatus.PAUSED, "n"), session, NOW)
    assert exc.value.code == RoomAccessErrorCode.ROOM_PAUSED


# --- flags --------------------------------------------------------------------


def test_severity_rule() -> None:
    assert severity_for_entity_types(frozenset({"PERSON"})) == FlagSeverity.LOW
    assert (
        severity_for_entity_types(frozenset({"EMAIL_ADDRESS", "PERSON"}))
        == FlagSeverity.MEDIUM
    )
    assert (
        severity_for_entity_types(frozenset({"IBAN_CODE", "EMAIL_ADDRESS"}))
        == FlagSeverity.HIGH
    )
    assert severity_for_entity_types(frozenset({"SOMETHINGNEW"})) == FlagSeverity.MEDIUM


def test_flag_details_round_trip_without_surfaces() -> None:
    details = build_flag_details(
        [
            EntityScore(type="EMAIL", score=0.98765, masked=True),
            EntityScore(type="ADDRESS", score=0.9, masked=False),
        ]
    )
    assert "surface" not in details
    assert parse_flag_details(details) == [
        EntityScore(type="EMAIL", score=0.988, masked=True),
        EntityScore(type="ADDRESS", score=0.9, masked=False),
    ]


# --- LLM input ----------------------------------------------------------------


def test_build_room_llm_messages_maps_roles_and_skips_teacher() -> None:
    history = [
        _msg(RoomMessageRole.STUDENT, "q1"),
        _msg(RoomMessageRole.TEACHER, "focus on 1815"),
        _msg(RoomMessageRole.ASSISTANT, "a1"),
    ]
    assert build_room_llm_messages(history) == [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "a1"},
    ]


def test_system_prompt_appends_recent_teacher_messages() -> None:
    teacher = [_msg(RoomMessageRole.TEACHER, f"note {i}") for i in range(7)]
    prompt = build_supervised_system_prompt("Be brief.", teacher, 5, None)
    assert prompt.startswith("Be brief.")
    assert "- note 2" in prompt and "- note 6" in prompt
    assert "- note 1" not in prompt


def test_room_name_shows_to_the_student_but_not_to_the_llm() -> None:
    mapping = {"[PERSON_1]": "léa", "[PERSON_2]": "Tom Muller"}
    shown = unmask_room_name("[PERSON_1], ask [PERSON_2] for help", mapping, "Léa W.")
    assert shown == "léa, ask [PERSON_2] for help"
    assert unmask_room_name("[PERSON_1], hi", mapping, None) == "[PERSON_1], hi"

    prompt = build_supervised_system_prompt(
        "Be brief.", [_msg(RoomMessageRole.TEACHER, shown)], 5, "Léa W."
    )
    assert f"- {STUDENT_NAME_TOKEN}, ask [PERSON_2] for help" in prompt
    # only whole words: "Léandre" is not the student
    assert mask_room_name("Léandre and Léa", "Léa W.") == (
        f"Léandre and {STUDENT_NAME_TOKEN}"
    )


def test_system_prompt_without_teacher_messages_keeps_room_context() -> None:
    assert (
        build_supervised_system_prompt("Be brief.", [], 5, None)
        == f"Be brief.\n\n{SUPERVISED_ROOM_CONTEXT}"
    )
    assert (
        build_supervised_system_prompt(None, [], 5, None)
        == f"{ASSISTANT_PERSONA}\n\n{SUPERVISED_ROOM_CONTEXT}"
    )
