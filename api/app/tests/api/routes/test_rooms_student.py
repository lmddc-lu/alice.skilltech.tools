"""Tests for the student side of supervised rooms: code entry, room info,
messages and the room chat stream."""

import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.api_v2.routes.supervised import rooms_student
from app.api_v2.routes.supervised.deps import (
    load_entry_target,
    load_room_public,
    require_bound_room,
)
from app.api_v2.routes.supervised.rooms_student import (
    _claim_open_room,
    enter_room,
    get_room_entry,
    get_room_info,
    list_room_messages_for_student,
    room_chat_stream,
)
from app.api_v2.routes.supervised.schemas import (
    RoomChatRequest,
    RoomEntryRequest,
    RoomPublicInfo,
)
from app.core.event_bus import InMemoryEventBus, session_channel
from app.core.rate_limit import limiter
from app.models.enums import (
    FlagSeverity,
    InterfaceLanguage,
    OpeningQuestionSource,
    PiiChoice,
    RoomAccessErrorCode,
    RoomMessageRole,
    SessionIdentificationMode,
    SessionRoomStatus,
    SupervisedEventKind,
)
from app.models.tables import (
    Chatbot,
    KnowledgeBase,
    SessionRoom,
    SupervisedSession,
    User,
)
from app.repositories.supervised import SessionRoomRepository
from app.services.pii_filter_service import DetectedPii, EntityScore, RedactedText
from app.services.supervised_service import (
    RoomAccessError,
    generate_binding_nonce,
    parse_flag_details,
)
from app.tests.supervised_factories import (
    error_detail,
    make_chatbot,
    make_request,
    make_session,
    room_cookie_from_response,
)


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


@pytest.fixture
def open_session(db: Session, test_user: User) -> SupervisedSession:
    chatbot = make_chatbot(db, test_user)
    return make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.OPEN,
        [None, None],
        timedelta(hours=1),
    )


async def _enter(
    db: Session, body: RoomEntryRequest, cookies: dict[str, str]
) -> tuple[RoomPublicInfo, Response, dict[str, str]]:
    """Call the entry endpoint and return the room, the response and the
    browser's cookie jar with the new cookie added."""
    response = Response()
    info = await enter_room(
        make_request("POST", {}, cookies), response, body, db, InMemoryEventBus()
    )
    name, value = room_cookie_from_response(response.headers["set-cookie"])
    return info, response, {**cookies, name: value}


def _session_code(session_row: SupervisedSession) -> str:
    assert session_row.access_code is not None
    return session_row.access_code


def _room_code(room: SessionRoom) -> str:
    assert room.access_code is not None
    return room.access_code


def test_room_info_is_the_room_page_header(
    db: Session, open_session: SupervisedSession
) -> None:
    chatbot = db.get(Chatbot, open_session.chatbot_id)
    assert chatbot is not None
    chatbot.prompt_suggestions = json.dumps({"fr": ["Qui était Napoléon ?"]})
    db.add(chatbot)
    db.commit()
    code = open_session.rooms[0].join_code
    info = get_room_info(
        make_request("GET", {"join_code": code}, {}), code, load_room_public(code, db)
    )
    assert info.prompt_suggestions == {InterfaceLanguage.FR: ["Qui était Napoléon ?"]}
    assert info.bound_here is False
    assert info.chatbot_name == "Histoire"
    assert info.ends_at.tzinfo is not None


def test_entry_info_tells_what_the_code_leads_to(
    db: Session, test_user: User, open_session: SupervisedSession
) -> None:
    info = get_room_entry(make_request("GET", {}, {}), _session_code(open_session), db)
    assert info.requires_pseudonym is True
    assert info.room_name is None and info.held_join_code is None
    assert info.chatbot_name == "Histoire"

    named = make_session(
        db,
        test_user,
        make_chatbot(db, test_user),
        SessionIdentificationMode.NAMED,
        ["Groupe 1"],
        timedelta(hours=1),
    )
    # students may type the code in any case, with stray spaces
    typed = f" {_room_code(named.rooms[0]).lower()} "
    info = get_room_entry(make_request("GET", {}, {}), typed, db)
    assert info.requires_pseudonym is False
    assert info.room_name == "Groupe 1"


def test_unknown_codes_are_404_with_a_code(db: Session) -> None:
    with pytest.raises(HTTPException) as exc:
        load_entry_target("ZZZZZZ", db)
    assert exc.value.status_code == 404
    assert error_detail(exc.value) == {"code": "room_not_found"}

    with pytest.raises(HTTPException) as exc:
        load_room_public("nope", db)
    assert exc.value.status_code == 404
    assert error_detail(exc.value) == {"code": "room_not_found"}


async def test_open_entry_assigns_free_rooms_until_full(
    db: Session, open_session: SupervisedSession
) -> None:
    code = _session_code(open_session)

    with pytest.raises(HTTPException) as exc:
        await _enter(
            db,
            RoomEntryRequest(
                access_code=code, pseudonym=None, language=InterfaceLanguage.FR
            ),
            {},
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        422,
        {"code": "pseudonym_required"},
    )

    lea, response, lea_jar = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym=" Léa W. ", language=InterfaceLanguage.FR
        ),
        {},
    )
    header = response.headers["set-cookie"]
    assert "Path=/api/v2/rooms;" in header and "HttpOnly" in header
    assert lea.join_code == open_session.rooms[0].join_code
    assert lea.room_name == "Léa W." and lea.bound_here is True

    tom, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Tom", language=InterfaceLanguage.FR
        ),
        {},
    )
    assert tom.join_code == open_session.rooms[1].join_code

    with pytest.raises(HTTPException) as exc:
        await _enter(
            db,
            RoomEntryRequest(
                access_code=code, pseudonym="Zoé", language=InterfaceLanguage.FR
            ),
            {},
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        409,
        {"code": "session_full"},
    )

    # Léa's browser, typing the code again, goes back to her room
    entry = get_room_entry(make_request("GET", {}, lea_jar), code, db)
    assert entry.held_join_code == lea.join_code
    again, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym=None, language=InterfaceLanguage.FR
        ),
        lea_jar,
    )
    assert again.join_code == lea.join_code


def test_open_entry_skips_rooms_classmates_took_meanwhile(
    db: Session, test_engine: Engine, test_user: User
) -> None:
    session_row = make_session(
        db,
        test_user,
        make_chatbot(db, test_user),
        SessionIdentificationMode.OPEN,
        [None, None, None],
        timedelta(hours=1),
    )
    # this request has read the free rooms...
    first, second, third = session_row.rooms
    # ...then two classmates' requests claim the first two
    now = datetime.now(UTC)
    with Session(test_engine) as other:
        classmates = SessionRoomRepository(other)
        for room_id, name in ((first.id, "Tom"), (second.id, "Zoé")):
            room = other.get(SessionRoom, room_id)
            assert room is not None
            assert classmates.claim(room, generate_binding_nonce(), name, now)

    room = _claim_open_room(SessionRoomRepository(db), session_row, "Léa", now)
    assert room.id == third.id and room.name == "Léa"

    with pytest.raises(RoomAccessError) as exc:
        _claim_open_room(SessionRoomRepository(db), session_row, "Max", now)
    assert exc.value.code == RoomAccessErrorCode.SESSION_FULL


async def test_reset_room_keeps_the_name_first_typed(
    db: Session, open_session: SupervisedSession
) -> None:
    code = _session_code(open_session)
    lea, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Léa", language=InterfaceLanguage.FR
        ),
        {},
    )
    room = SessionRoomRepository(db).get_by_join_code(lea.join_code)
    assert room is not None
    SessionRoomRepository(db).reset_binding(room)

    back, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym=" léa ", language=InterfaceLanguage.FR
        ),
        {},
    )
    assert (back.join_code, back.room_name) == (lea.join_code, "Léa")


async def test_reset_room_goes_back_to_the_same_pseudonym(
    db: Session, open_session: SupervisedSession
) -> None:
    code = _session_code(open_session)
    lea, _, lea_jar = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Léa", language=InterfaceLanguage.FR
        ),
        {},
    )
    room = SessionRoomRepository(db).get_by_join_code(lea.join_code)
    assert room is not None

    # after the teacher resets access, the old cookie is refused
    SessionRoomRepository(db).reset_binding(room)
    with pytest.raises(HTTPException) as exc:
        require_bound_room(
            make_request("GET", {"join_code": lea.join_code}, lea_jar),
            lea.join_code,
            db,
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        403,
        {"code": "room_access_revoked"},
    )

    # someone else does not get Léa's room, Léa on a new device does
    tom, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Tom", language=InterfaceLanguage.FR
        ),
        {},
    )
    assert tom.join_code != lea.join_code
    back, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="léa", language=InterfaceLanguage.FR
        ),
        {},
    )
    assert back.join_code == lea.join_code


async def test_named_entry_leads_to_its_room_and_refuses_other_devices(
    db: Session, test_user: User
) -> None:
    named = make_session(
        db,
        test_user,
        make_chatbot(db, test_user),
        SessionIdentificationMode.NAMED,
        ["A", "B"],
        timedelta(hours=1),
    )
    code = _room_code(named.rooms[1])

    room_b, _, jar = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym=None, language=InterfaceLanguage.FR
        ),
        {},
    )
    assert room_b.join_code == named.rooms[1].join_code
    assert room_b.room_name == "B"

    with pytest.raises(HTTPException) as exc:
        await _enter(
            db,
            RoomEntryRequest(
                access_code=code, pseudonym=None, language=InterfaceLanguage.FR
            ),
            {},
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        409,
        {"code": "room_full"},
    )

    # the first device, after a reload, gets back in with a fresh cookie
    _, _, jar_again = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym=None, language=InterfaceLanguage.FR
        ),
        jar,
    )
    ctx = require_bound_room(
        make_request("GET", {"join_code": room_b.join_code}, jar_again),
        room_b.join_code,
        db,
    )
    assert ctx.room.id == named.rooms[1].id


async def test_first_entry_opens_the_transcript_with_the_opening_question(
    db: Session, open_session: SupervisedSession
) -> None:
    chatbot = db.get(Chatbot, open_session.chatbot_id)
    assert chatbot is not None
    chatbot.opening_question = json.dumps(
        {"fr": "Qu'as-tu retenu du cours d'hier ?", "en": "What do you remember?"}
    )
    db.add(chatbot)
    db.commit()
    code = _session_code(open_session)

    info, _, jar = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Léa", language=InterfaceLanguage.FR
        ),
        {},
    )
    # entering again from the same browser must not ask again
    await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym=None, language=InterfaceLanguage.FR
        ),
        jar,
    )

    room = SessionRoomRepository(db).get_by_join_code(info.join_code)
    assert room is not None
    messages = SessionRoomRepository(db).list_messages(room.id, 0, 10)
    assert [(m.role, m.content) for m in messages] == [
        (RoomMessageRole.ASSISTANT, "Qu'as-tu retenu du cours d'hier ?")
    ]

    # a student whose interface language has no question writes first
    info, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Tom", language=InterfaceLanguage.DE
        ),
        {},
    )
    room = SessionRoomRepository(db).get_by_join_code(info.join_code)
    assert room is not None
    assert SessionRoomRepository(db).list_messages(room.id, 0, 10) == []


async def test_session_welcome_overrides_the_chatbot(
    db: Session, open_session: SupervisedSession
) -> None:
    chatbot = db.get(Chatbot, open_session.chatbot_id)
    assert chatbot is not None
    chatbot.opening_question = json.dumps({"fr": "Qu'as-tu retenu du cours d'hier ?"})
    chatbot.prompt_suggestions = json.dumps({"fr": ["Qui était Napoléon ?"]})
    open_session.prompt_suggestions = json.dumps({"fr": ["Explique le Zollverein"]})
    open_session.opening_question_source = OpeningQuestionSource.SESSION
    open_session.opening_question = json.dumps({"fr": "Quelle période étudies-tu ?"})
    db.add_all([chatbot, open_session])
    db.commit()
    code = _session_code(open_session)

    info, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Léa", language=InterfaceLanguage.FR
        ),
        {},
    )
    assert info.prompt_suggestions == {InterfaceLanguage.FR: ["Explique le Zollverein"]}
    room = SessionRoomRepository(db).get_by_join_code(info.join_code)
    assert room is not None
    messages = SessionRoomRepository(db).list_messages(room.id, 0, 10)
    assert [m.content for m in messages] == ["Quelle période étudies-tu ?"]

    # no opening question: the next room starts empty
    open_session.opening_question_source = OpeningQuestionSource.NONE
    open_session.opening_question = None
    db.add(open_session)
    db.commit()
    info, _, _ = await _enter(
        db,
        RoomEntryRequest(
            access_code=code, pseudonym="Tom", language=InterfaceLanguage.FR
        ),
        {},
    )
    room = SessionRoomRepository(db).get_by_join_code(info.join_code)
    assert room is not None
    assert SessionRoomRepository(db).list_messages(room.id, 0, 10) == []


async def test_entry_refused_when_room_closed_or_session_ended(
    db: Session, test_user: User
) -> None:
    chatbot = make_chatbot(db, test_user)
    ended = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["A"],
        timedelta(minutes=-1),
    )
    ended_code = _room_code(ended.rooms[0])
    with pytest.raises(HTTPException) as exc:
        get_room_entry(make_request("GET", {}, {}), ended_code, db)
    assert (exc.value.status_code, error_detail(exc.value)) == (
        410,
        {"code": "session_ended"},
    )
    with pytest.raises(HTTPException) as exc:
        await _enter(
            db,
            RoomEntryRequest(
                access_code=ended_code, pseudonym=None, language=InterfaceLanguage.FR
            ),
            {},
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        410,
        {"code": "session_ended"},
    )

    live = make_session(
        db,
        test_user,
        chatbot,
        SessionIdentificationMode.NAMED,
        ["B"],
        timedelta(hours=1),
    )
    SessionRoomRepository(db).set_status(
        live.rooms[0], SessionRoomStatus.CLOSED, datetime.now(UTC)
    )
    with pytest.raises(HTTPException) as exc:
        await _enter(
            db,
            RoomEntryRequest(
                access_code=_room_code(live.rooms[0]),
                pseudonym=None,
                language=InterfaceLanguage.FR,
            ),
            {},
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        409,
        {"code": "room_closed"},
    )


# --- chat stream --------------------------------------------------------------


def _openai_chunk(content: str) -> bytes:
    return (
        "data: "
        + json.dumps({"choices": [{"index": 0, "delta": {"content": content}}]})
        + "\n\n"
    ).encode()


async def _collect(response) -> str:  # type: ignore[no-untyped-def]
    parts: list[bytes] = []
    async for chunk in response.body_iterator:
        parts.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(parts).decode()


async def test_chat_turn_redacts_stores_flags_and_keeps_placeholders(
    db: Session,
    test_engine: Engine,
    open_session: SupervisedSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room = open_session.rooms[0]
    code = room.join_code
    repo = SessionRoomRepository(db)
    repo.claim(room, "nonce", "Léa", datetime.now(UTC))
    repo.append_message(
        room.id, RoomMessageRole.TEACHER, "Stay on 1815", datetime.now(UTC)
    )

    async def redact(_text: str, choice: PiiChoice) -> RedactedText:
        assert choice == PiiChoice.MASK
        return RedactedText(
            text="send it to [EMAIL_ADDRESS_1]",
            mapping={"[EMAIL_ADDRESS_1]": "lea@example.lu"},
            entities=[EntityScore(type="EMAIL_ADDRESS", score=0.99, masked=True)],
            to_confirm=[DetectedPii(type="EMAIL_ADDRESS", surface="lea@example.lu")],
        )

    seen: dict[str, object] = {}

    async def fake_stream(messages, _target, persona, _token, _cite):  # type: ignore[no-untyped-def]
        seen["messages"] = messages
        seen["persona"] = persona
        yield _openai_chunk("Sure, [EMAIL_ADD")
        yield _openai_chunk("RESS_1] noted.")
        yield b"data: [DONE]\n\n"

    async def no_trailer(_token, _text, _include_debug_chunks):  # type: ignore[no-untyped-def]
        return []

    monkeypatch.setattr(rooms_student, "redact_text_with_entities", redact)
    monkeypatch.setattr(rooms_student, "stream_kb_answer", fake_stream)
    monkeypatch.setattr(rooms_student, "fetch_chat_trailer_events", no_trailer)
    monkeypatch.setattr(
        rooms_student,
        "ensure_chatbot_ready",
        lambda db_, cb: KnowledgeBase(name="kb", user_id=cb.owner_id),
    )
    monkeypatch.setattr(rooms_student, "engine", test_engine)

    from app.services.room_auth import issue_room_token

    jar = {
        f"room_{code}": issue_room_token(
            room.id, "nonce", datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1)
        )
    }
    request = make_request("POST", {"join_code": code}, jar)
    bus = InMemoryEventBus()
    async with bus.subscribe(session_channel(open_session.id)) as teacher:
        response = await room_chat_stream(
            request,
            code,
            RoomChatRequest(
                content="send it to lea@example.lu", pii_choice=PiiChoice.MASK
            ),
            require_bound_room(request, code, db),
            db,
            bus,
        )
        body = await _collect(response)

        kinds = []
        while (event := await teacher.next(0.05)) is not None:
            kinds.append(event.kind)
    assert kinds == [
        SupervisedEventKind.MESSAGE,
        SupervisedEventKind.FLAG,
        SupervisedEventKind.MESSAGE,
    ]

    # the student sees the answer as the LLM wrote it, placeholders kept, and
    # a flag notice
    assert '"flag": {"category": "personal_data", "message_seq": 2}' in body
    assert "pii_filtered" not in body
    assert "lea@example.lu" not in body
    assert "[EMAIL_ADD" in body and "RESS_1] noted." in body

    # the transcript keeps placeholders only, for both roles
    transcript = repo.list_messages(room.id, 0, 100)
    assert [(m.role, m.content) for m in transcript] == [
        (RoomMessageRole.TEACHER, "Stay on 1815"),
        (RoomMessageRole.STUDENT, "send it to [EMAIL_ADDRESS_1]"),
        (RoomMessageRole.ASSISTANT, "Sure, [EMAIL_ADDRESS_1] noted."),
    ]
    flags = repo.list_flags(room.id)
    assert len(flags) == 1 and flags[0].severity == FlagSeverity.MEDIUM
    assert "lea@example.lu" not in flags[0].details

    # the LLM got the redacted history without the teacher line, and the
    # teacher's instruction through the system prompt
    assert seen["messages"] == [
        {"role": "user", "content": "send it to [EMAIL_ADDRESS_1]"}
    ]
    assert "Stay on 1815" in str(seen["persona"])


async def test_chat_turn_asks_before_personal_data_and_stores_what_was_kept(
    db: Session,
    test_engine: Engine,
    open_session: SupervisedSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room = open_session.rooms[0]
    code = room.join_code
    repo = SessionRoomRepository(db)
    repo.claim(room, "nonce", "Léa", datetime.now(UTC))
    from app.services.room_auth import issue_room_token

    jar = {
        f"room_{code}": issue_room_token(
            room.id, "nonce", datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1)
        )
    }
    request = make_request("POST", {"join_code": code}, jar)
    bus = InMemoryEventBus()

    # "keep" leaves the name in the text; "mask" would replace it.
    async def redact(text: str, choice: PiiChoice) -> RedactedText:
        return RedactedText(
            text=text if choice == PiiChoice.KEEP else "I am [PERSON_1]",
            mapping={} if choice == PiiChoice.KEEP else {"[PERSON_1]": "Kevin"},
            entities=[
                EntityScore(type="PERSON", score=0.93, masked=choice == PiiChoice.MASK)
            ],
            to_confirm=[DetectedPii(type="PERSON", surface="Kevin")],
        )

    seen: dict[str, object] = {}

    async def fake_stream(messages, _target, _persona, _token, _cite):  # type: ignore[no-untyped-def]
        seen["messages"] = messages
        yield _openai_chunk("Hi Kevin.")
        yield b"data: [DONE]\n\n"

    async def no_trailer(_token, _text, _include_debug_chunks):  # type: ignore[no-untyped-def]
        return []

    monkeypatch.setattr(rooms_student, "redact_text_with_entities", redact)
    monkeypatch.setattr(rooms_student, "stream_kb_answer", fake_stream)
    monkeypatch.setattr(rooms_student, "fetch_chat_trailer_events", no_trailer)
    monkeypatch.setattr(
        rooms_student,
        "ensure_chatbot_ready",
        lambda db_, cb: KnowledgeBase(name="kb", user_id=cb.owner_id),
    )
    monkeypatch.setattr(rooms_student, "engine", test_engine)

    # no choice yet: refused with the detected words, nothing stored or flagged
    with pytest.raises(HTTPException) as exc:
        await room_chat_stream(
            request,
            code,
            RoomChatRequest(content="I am Kevin"),
            require_bound_room(request, code, db),
            db,
            bus,
        )
    # the detail is a dict here, typed as str by FastAPI
    detail: object = exc.value.detail
    assert exc.value.status_code == 409
    assert detail == {
        "code": "pii_confirmation_required",
        "detected": [{"type": "PERSON", "surface": "Kevin"}],
    }
    assert repo.list_messages(room.id, 0, 100) == []
    assert repo.list_flags(room.id) == []

    # kept: the LLM and the transcript get the name, the teacher still gets a flag
    response = await room_chat_stream(
        request,
        code,
        RoomChatRequest(content="I am Kevin", pii_choice=PiiChoice.KEEP),
        require_bound_room(request, code, db),
        db,
        bus,
    )
    await _collect(response)
    assert seen["messages"] == [{"role": "user", "content": "I am Kevin"}]
    student_messages = [
        m.content
        for m in repo.list_messages(room.id, 0, 100)
        if m.role == RoomMessageRole.STUDENT
    ]
    assert student_messages == ["I am Kevin"]
    flags = repo.list_flags(room.id)
    assert len(flags) == 1 and flags[0].severity == FlagSeverity.LOW
    # the teacher is told the name was sent as typed, not removed
    assert parse_flag_details(flags[0].details) == [
        EntityScore(type="PERSON", score=0.93, masked=False)
    ]


async def test_chat_refused_on_paused_room_and_when_filter_is_down(
    db: Session, open_session: SupervisedSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    room = open_session.rooms[0]
    code = room.join_code
    repo = SessionRoomRepository(db)
    repo.claim(room, "nonce", "Léa", datetime.now(UTC))
    from app.services.room_auth import issue_room_token

    jar = {
        f"room_{code}": issue_room_token(
            room.id, "nonce", datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1)
        )
    }
    request = make_request("POST", {"join_code": code}, jar)
    bus = InMemoryEventBus()

    async def down(_text: str, _choice: PiiChoice) -> RedactedText:
        raise HTTPException(status_code=502, detail="PII filter unavailable")

    monkeypatch.setattr(rooms_student, "redact_text_with_entities", down)
    monkeypatch.setattr(
        rooms_student,
        "ensure_chatbot_ready",
        lambda db_, cb: KnowledgeBase(name="kb", user_id=cb.owner_id),
    )
    with pytest.raises(HTTPException) as exc:
        await room_chat_stream(
            request,
            code,
            RoomChatRequest(content="hi"),
            require_bound_room(request, code, db),
            db,
            bus,
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        502,
        {"code": "pii_filter_unavailable"},
    )

    repo.set_status(room, SessionRoomStatus.PAUSED, datetime.now(UTC))
    with pytest.raises(HTTPException) as exc:
        await room_chat_stream(
            request,
            code,
            RoomChatRequest(content="hi"),
            require_bound_room(request, code, db),
            db,
            bus,
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        409,
        {"code": "room_paused"},
    )


async def test_chat_refused_when_chatbot_disabled(
    db: Session, open_session: SupervisedSession
) -> None:
    room = open_session.rooms[0]
    code = room.join_code
    SessionRoomRepository(db).claim(room, "nonce", "Léa", datetime.now(UTC))
    from app.services.room_auth import issue_room_token

    jar = {
        f"room_{code}": issue_room_token(
            room.id, "nonce", datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1)
        )
    }
    request = make_request("POST", {"join_code": code}, jar)
    chatbot = db.get(Chatbot, open_session.chatbot_id)
    assert chatbot is not None
    chatbot.enabled = False
    db.add(chatbot)
    db.commit()

    with pytest.raises(HTTPException) as exc:
        await room_chat_stream(
            request,
            code,
            RoomChatRequest(content="hi"),
            require_bound_room(request, code, db),
            db,
            InMemoryEventBus(),
        )
    assert (exc.value.status_code, error_detail(exc.value)) == (
        409,
        {"code": "chatbot_unavailable"},
    )


def test_student_messages_need_the_cookie(
    db: Session, open_session: SupervisedSession
) -> None:
    room = open_session.rooms[0]
    code = room.join_code
    with pytest.raises(HTTPException) as exc:
        require_bound_room(make_request("GET", {"join_code": code}, {}), code, db)
    assert exc.value.status_code == 403

    SessionRoomRepository(db).claim(room, "nonce", "Léa", datetime.now(UTC))
    from app.services.room_auth import issue_room_token

    jar = {
        f"room_{code}": issue_room_token(
            room.id, "nonce", datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1)
        )
    }
    request = make_request("GET", {"join_code": code}, jar)
    assert (
        list_room_messages_for_student(
            request, code, require_bound_room(request, code, db), db, 0
        )
        == []
    )


async def _drain(gen: AsyncIterator[bytes]) -> list[bytes]:
    return [chunk async for chunk in gen]
