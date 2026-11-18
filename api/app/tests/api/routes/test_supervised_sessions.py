"""Tests for the teacher side of supervised sessions.

Endpoint functions are called directly with the SQLite ``db`` fixture, an
in-memory event bus and a bare request; the rate limiter is switched off.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlmodel import Session

from app.api_v2.routes.supervised import rooms_teacher
from app.api_v2.routes.supervised.deps import load_session_for_actor
from app.api_v2.routes.supervised.rooms_teacher import (
    close_room,
    dismiss_room_flag,
    list_room_flags,
    list_room_messages,
    pause_room,
    reset_room_access,
    resume_room,
    send_teacher_message,
)
from app.api_v2.routes.supervised.schemas import (
    RoomsSpecIn,
    SessionWelcome,
    SupervisedSessionCreate,
    TeacherMessageCreate,
)
from app.api_v2.routes.supervised.sessions import (
    create_supervised_session,
    end_supervised_session,
    get_supervised_session,
    list_supervised_sessions,
    pause_all_rooms,
    update_session_welcome,
)
from app.core.event_bus import InMemoryEventBus, room_channel, session_channel
from app.core.rate_limit import limiter
from app.models.enums import (
    ChatbotPersonaType,
    FlagCategory,
    FlagSeverity,
    InterfaceLanguage,
    OpeningQuestionSource,
    PiiChoice,
    RoomMessageRole,
    RoomSummaryStatus,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedEventKind,
    SupervisedSessionStatus,
    UserRole,
)
from app.models.tables import User
from app.repositories.supervised import SessionRoomRepository
from app.tests.supervised_factories import (
    error_detail,
    make_chatbot,
    make_request,
    make_session,
)


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


@pytest.fixture
def other_user(db: Session) -> User:
    user = User(email="other@example.com", role=UserRole.USER.value, name="Other")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


CHATBOT_WELCOME = SessionWelcome(
    prompt_suggestions=None,
    opening_question_source=OpeningQuestionSource.CHATBOT,
    opening_question=None,
)


def _create_body(chatbot_id: uuid.UUID, **overrides: object) -> SupervisedSessionCreate:
    data: dict[str, object] = {
        "chatbot_id": chatbot_id,
        "title": "3eB mardi",
        "identification_mode": SessionIdentificationMode.NAMED,
        "language": InterfaceLanguage.FR,
        "ends_at": datetime.now(UTC) + timedelta(hours=1),
        "rooms": RoomsSpecIn(count=None, names=["Groupe 1", "Groupe 2"]),
        "welcome": CHATBOT_WELCOME,
    }
    data.update(overrides)
    return SupervisedSessionCreate(**data)  # type: ignore[arg-type]


# --- create -------------------------------------------------------------------


def test_create_named_session_with_per_room_codes(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    detail = create_supervised_session(
        make_request("POST", {}, {}), _create_body(chatbot.id), db, test_user
    )

    assert detail.status == SupervisedSessionStatus.ACTIVE
    assert [r.name for r in detail.rooms] == ["Groupe 1", "Groupe 2"]
    assert all(r.access_code and len(r.access_code) == 6 for r in detail.rooms)
    assert len({r.access_code for r in detail.rooms}) == 2
    assert len({r.join_code for r in detail.rooms}) == 2
    assert detail.access_code is None
    assert detail.join_url.endswith("/join")
    assert detail.ends_at.tzinfo is not None


def test_create_rejects_foreign_chatbot_and_bad_end_time(
    db: Session, test_user: User, other_user: User
) -> None:
    chatbot = make_chatbot(db, other_user)
    with pytest.raises(HTTPException) as exc:
        create_supervised_session(
            make_request("POST", {}, {}), _create_body(chatbot.id), db, test_user
        )
    assert exc.value.status_code == 403

    own = make_chatbot(db, test_user)
    with pytest.raises(HTTPException) as exc:
        create_supervised_session(
            make_request("POST", {}, {}),
            _create_body(own.id, ends_at=datetime.now(UTC) + timedelta(hours=25)),
            db,
            test_user,
        )
    assert exc.value.status_code == 422


def test_create_open_session_with_one_session_code(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    detail = create_supervised_session(
        make_request("POST", {}, {}),
        _create_body(
            chatbot.id,
            identification_mode=SessionIdentificationMode.OPEN,
            rooms=RoomsSpecIn(count=3, names=None),
        ),
        db,
        test_user,
    )
    assert detail.access_code is not None and len(detail.access_code) == 6
    assert [r.name for r in detail.rooms] == [None, None, None]
    assert all(r.access_code is None for r in detail.rooms)


def test_admin_may_create_on_any_chatbot(
    db: Session, test_user: User, admin_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    detail = create_supervised_session(
        make_request("POST", {}, {}), _create_body(chatbot.id), db, admin_user
    )
    assert detail.chatbot_id == chatbot.id


# --- listing and access -------------------------------------------------------


def test_list_is_scoped_to_owner_and_detail_is_guarded(
    db: Session, test_user: User, other_user: User, admin_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    mine = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(1),
    )
    make_session(
        db,
        other_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["B"],
        timedelta(1),
    )

    assert [s.id for s in list_supervised_sessions(db, test_user, "mine")] == [mine.id]
    assert len(list_supervised_sessions(db, admin_user, "all")) == 2
    with pytest.raises(HTTPException) as exc:
        list_supervised_sessions(db, test_user, "all")
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        load_session_for_actor(mine.id, db, other_user)
    assert exc.value.status_code == 403
    assert load_session_for_actor(mine.id, db, admin_user).id == mine.id


def test_list_carries_chatbot_look_until_it_is_deleted(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    chatbot.avatar_storage_path = "avatars/abc123.png"
    db.add(chatbot)
    db.commit()
    kept = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(1),
    )
    orphan = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["B"],
        timedelta(1),
    )
    # what the SET NULL foreign key does once the chatbot is deleted
    orphan.chatbot_id = None
    db.add(orphan)
    db.commit()

    by_id = {s.id: s for s in list_supervised_sessions(db, test_user, "mine")}
    assert by_id[kept.id].chatbot_avatar_url == (
        f"/api/v2/chatbots/{chatbot.id}/avatar?v=abc123"
    )
    assert by_id[kept.id].chatbot_persona_type == ChatbotPersonaType.ASSISTANT
    assert by_id[orphan.id].chatbot_avatar_url is None
    assert by_id[orphan.id].chatbot_persona_type is None


async def test_detail_carries_chatbot_look(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(1),
    )
    detail = await get_supervised_session(session_row, db, InMemoryEventBus())
    assert detail.chatbot_persona_type == ChatbotPersonaType.ASSISTANT
    assert detail.chatbot_avatar_url is None


async def test_detail_reports_presence(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A", "B"],
        timedelta(1),
    )
    bus = InMemoryEventBus()
    await bus.mark_present(session_row.rooms[0].id, 60)

    detail = await get_supervised_session(session_row, db, bus)
    assert [r.connected for r in detail.rooms] == [True, False]


# --- welcome settings ---------------------------------------------------------


def test_welcome_settings_are_validated() -> None:
    with pytest.raises(ValidationError):
        SessionWelcome(
            prompt_suggestions=None,
            opening_question_source=OpeningQuestionSource.SESSION,
            opening_question=None,
        )
    with pytest.raises(ValidationError):
        SessionWelcome(
            prompt_suggestions=None,
            opening_question_source=OpeningQuestionSource.NONE,
            opening_question={InterfaceLanguage.FR: "Bonjour ?"},
        )
    with pytest.raises(ValidationError):
        SessionWelcome(
            prompt_suggestions=None,
            opening_question_source=OpeningQuestionSource.SESSION,
            opening_question={},
        )
    with pytest.raises(ValidationError):
        SessionWelcome(
            prompt_suggestions={
                InterfaceLanguage.FR: [f"Question {i}" for i in range(11)]
            },
            opening_question_source=OpeningQuestionSource.CHATBOT,
            opening_question=None,
        )


async def test_welcome_is_set_on_create_and_editable_while_live(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    own = SessionWelcome(
        prompt_suggestions={InterfaceLanguage.FR: ["  Explique le pH  "]},
        opening_question_source=OpeningQuestionSource.SESSION,
        opening_question={InterfaceLanguage.FR: "Sur quoi travailles-tu ?"},
    )
    detail = create_supervised_session(
        make_request("POST", {}, {}),
        _create_body(chatbot.id, welcome=own),
        db,
        test_user,
    )
    assert detail.welcome.prompt_suggestions == {
        InterfaceLanguage.FR: ["Explique le pH"]
    }
    assert detail.welcome.opening_question == {
        InterfaceLanguage.FR: "Sur quoi travailles-tu ?"
    }

    session_row = load_session_for_actor(detail.id, db, test_user)
    bus = InMemoryEventBus()
    async with bus.subscribe(room_channel(session_row.rooms[0].id)) as student:
        updated = await update_session_welcome(CHATBOT_WELCOME, session_row, db, bus)
        # open room pages hear about it, to refresh their suggestions
        assert (await student.next(0.1)).kind == SupervisedEventKind.ROOM  # type: ignore[union-attr]
    assert updated.welcome == CHATBOT_WELCOME

    await end_supervised_session(session_row, db, bus)
    with pytest.raises(HTTPException) as exc:
        await update_session_welcome(own, session_row, db, bus)
    assert exc.value.status_code == 409


# --- lifecycle ----------------------------------------------------------------


async def test_end_closes_rooms_and_publishes(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A", "B"],
        timedelta(1),
    )
    bus = InMemoryEventBus()
    async with (
        bus.subscribe(session_channel(session_row.id)) as teacher,
        bus.subscribe(room_channel(session_row.rooms[0].id)) as student,
    ):
        detail = await end_supervised_session(session_row, db, bus)

        assert detail.status == SupervisedSessionStatus.ENDED
        assert all(r.status == SessionRoomStatus.CLOSED for r in detail.rooms)
        # the rooms never got a message, so their summary is done on close
        assert all(r.summary_status == RoomSummaryStatus.DONE for r in detail.rooms)
        kinds = [(await teacher.next(0.1)).kind for _ in range(3)]  # type: ignore[union-attr]
        assert kinds == [
            SupervisedEventKind.ROOM,
            SupervisedEventKind.ROOM,
            SupervisedEventKind.SESSION,
        ]
        assert (await student.next(0.1)).kind == SupervisedEventKind.ROOM  # type: ignore[union-attr]

    with pytest.raises(HTTPException) as exc:
        await end_supervised_session(session_row, db, bus)
    assert exc.value.status_code == 409


async def test_room_transitions(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A", "B"],
        timedelta(1),
    )
    bus = InMemoryEventBus()
    room_a, room_b = session_row.rooms

    paused = await pause_room(session_row, room_a.id, db, bus)
    assert paused.status == SessionRoomStatus.PAUSED
    with pytest.raises(HTTPException) as exc:
        await pause_room(session_row, room_a.id, db, bus)
    assert exc.value.status_code == 409
    resumed = await resume_room(session_row, room_a.id, db, bus)
    assert resumed.status == SessionRoomStatus.OPEN

    detail = await pause_all_rooms(session_row, db, bus)
    assert all(r.status == SessionRoomStatus.PAUSED for r in detail.rooms)

    closed = await close_room(session_row, room_b.id, db, bus)
    assert closed.status == SessionRoomStatus.CLOSED
    # no message in the room: the summary is done on close, no sweep needed
    assert closed.summary_status == RoomSummaryStatus.DONE
    with pytest.raises(HTTPException) as exc:
        await resume_room(session_row, room_b.id, db, bus)
    assert exc.value.status_code == 409

    with pytest.raises(HTTPException) as exc:
        await pause_room(session_row, uuid.uuid4(), db, bus)
    assert exc.value.status_code == 404


async def test_reset_access_unbinds_and_tells_the_student(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(1),
    )
    room = session_row.rooms[0]
    SessionRoomRepository(db).claim(room, "nonce", None, datetime.now(UTC))
    bus = InMemoryEventBus()
    async with bus.subscribe(room_channel(room.id)) as student:
        out = await reset_room_access(session_row, room.id, db, bus)
        assert out.bound is False
        event = await student.next(0.1)
        assert event is not None and event.kind == SupervisedEventKind.ACCESS_REVOKED


# --- transcript, teacher messages, flags ------------------------------------------


async def test_teacher_message_is_redacted_stored_and_published(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_redact(text: str, choice: PiiChoice) -> tuple[str, dict[str, str]]:
        # a teacher is never asked: their messages are always fully masked
        assert choice == PiiChoice.MASK
        return text.replace("Léa", "[PERSON_1]"), {"[PERSON_1]": "Léa"}

    monkeypatch.setattr(rooms_teacher, "redact_text", fake_redact)
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(1),
    )
    room = session_row.rooms[0]
    bus = InMemoryEventBus()
    async with bus.subscribe(room_channel(room.id)) as student:
        out = await send_teacher_message(
            session_row,
            room.id,
            TeacherMessageCreate(content="Léa, no addresses"),
            db,
            bus,
        )
        assert out.role == RoomMessageRole.TEACHER
        assert out.content == "[PERSON_1], no addresses"
        assert out.seq == 1
        event = await student.next(0.1)
        assert event is not None and event.kind == SupervisedEventKind.MESSAGE
        assert event.seq == 1

    transcript = list_room_messages(session_row, room.id, db, 0)
    assert [m.content for m in transcript] == ["[PERSON_1], no addresses"]


def test_transcript_is_gone_after_purge(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(1),
    )
    room = session_row.rooms[0]
    repo = SessionRoomRepository(db)
    repo.append_message(room.id, RoomMessageRole.STUDENT, "hi", datetime.now(UTC))
    repo.set_status(room, SessionRoomStatus.CLOSED, datetime.now(UTC))
    repo.delete_transcript(room, datetime.now(UTC))

    with pytest.raises(HTTPException) as exc:
        list_room_messages(session_row, room.id, db, 0)
    assert exc.value.status_code == 410
    assert error_detail(exc.value) == {"code": "transcript_deleted"}


async def test_flags_list_and_dismiss(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    session_row = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(1),
    )
    room = session_row.rooms[0]
    repo = SessionRoomRepository(db)
    msg = repo.append_message(
        room.id, RoomMessageRole.STUDENT, "[EMAIL_1]", datetime.now(UTC)
    )
    repo.add_flag(
        room,
        msg.id,
        FlagCategory.PERSONAL_DATA,
        FlagSeverity.MEDIUM,
        "pii-filter",
        '[{"type": "EMAIL", "score": 0.99, "masked": true}]',
        datetime.now(UTC),
    )

    flags = list_room_flags(session_row, room.id, db)
    assert len(flags) == 1
    assert flags[0].message_seq == 1
    assert flags[0].entities[0].type == "EMAIL"

    # the dashboard shows the flag and the student's last message on the room
    detail = await get_supervised_session(session_row, db, InMemoryEventBus())
    assert detail.rooms[0].latest_flag == flags[0]
    last = detail.rooms[0].last_student_message
    assert last is not None and last.content == "[EMAIL_1]"

    out = await dismiss_room_flag(
        session_row, room.id, flags[0].id, db, InMemoryEventBus()
    )
    assert out.flag_count == 0 and out.max_flag_severity is None
    assert out.latest_flag is None
