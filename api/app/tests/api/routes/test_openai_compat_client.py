"""The API access endpoint, called the way users call it: with the OpenAI SDK.

The official ``openai`` client talks to the real FastAPI app in-process
(``TestClient`` is an ``httpx.Client``), so auth, routing, request parsing,
the response shape and the SSE framing are all checked as a real client sees
them. Only Hayhooks is stubbed: it streams a fixed answer and holds one
retrieved source, so the streaming route also sends its citations event after
``[DONE]``.
"""

import json
import uuid
from collections.abc import AsyncGenerator, Generator
from typing import Any

import openai
import pytest
from fastapi.testclient import TestClient
from openai.types.chat import ChatCompletionMessageParam
from sqlalchemy import Engine
from sqlmodel import Session

from app.api_v2.deps import get_db
from app.api_v2.routes import openai_compat
from app.main import fastapi_app
from app.models.tables import Chatbot, KnowledgeBase, User
from app.services import citation_service

ANSWER_PARTS = ["The passport ", "comes from ESPR [1]."]
SOURCES: list[dict[str, Any]] = [
    {
        "content": "ESPR introduces the digital product passport.",
        "score": 0.91,
        "document_id": "d1",
        "knowledge_only": False,
        "meta": {"filename": "espr.pdf", "file_id": "moodle_file_1", "chunk_index": 0},
    },
]
QUESTION: list[ChatCompletionMessageParam] = [
    {"role": "user", "content": "Where does the passport come from?"}
]


@pytest.fixture(autouse=True)
def stub_hayhooks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_stream(*_args: Any) -> AsyncGenerator[bytes]:
        for part in ANSWER_PARTS:
            delta = {"choices": [{"index": 0, "delta": {"content": part}}]}
            yield f"data: {json.dumps(delta)}\n".encode()

    async def fake_sources(_session_id: str) -> list[dict[str, Any]]:
        return SOURCES

    monkeypatch.setattr(openai_compat, "stream_kb_answer", fake_stream)
    monkeypatch.setattr(
        openai_compat,
        "ensure_chatbot_ready",
        lambda _db, cb: KnowledgeBase(name="kb", user_id=cb.owner_id),
    )
    monkeypatch.setattr(openai_compat, "get_session_sources", fake_sources)
    monkeypatch.setattr(citation_service, "get_session_sources", fake_sources)


@pytest.fixture
def chatbot(db: Session, test_user: User) -> Chatbot:
    bot = Chatbot(
        name="echt",
        owner_id=test_user.id,
        knowledge_base_id=uuid.uuid4(),
        api_enabled=True,
    )
    db.add(bot)
    db.commit()
    db.refresh(bot)
    return bot


@pytest.fixture
def http_client(db: Session) -> Generator[TestClient]:
    fastapi_app.dependency_overrides[get_db] = lambda: db
    yield TestClient(fastapi_app)
    fastapi_app.dependency_overrides.clear()


def _openai_client(http_client: TestClient, api_key: str) -> openai.OpenAI:
    return openai.OpenAI(
        base_url=f"{http_client.base_url}/api/v1",
        api_key=api_key,
        http_client=http_client,
        max_retries=0,
    )


def test_non_streaming_answer_with_citations(
    http_client: TestClient, chatbot: Chatbot
) -> None:
    client = _openai_client(http_client, chatbot.token)

    completion = client.chat.completions.create(model="default", messages=QUESTION)

    assert completion.model == "echt"
    assert completion.choices[0].message.content == "".join(ANSWER_PARTS)
    # citations is our extension: the SDK keeps it as an extra field
    citations = (completion.model_extra or {})["citations"]
    assert [c["id"] for c in citations] == [1]


def test_streaming_answer_stops_at_done(
    http_client: TestClient, chatbot: Chatbot
) -> None:
    client = _openai_client(http_client, chatbot.token)

    stream = client.chat.completions.create(
        model="default", messages=QUESTION, stream=True
    )
    chunks = list(stream)

    # the citations event after [DONE] must not reach a standard client
    assert "".join(c.choices[0].delta.content or "" for c in chunks) == "".join(
        ANSWER_PARTS
    )
    assert {c.model for c in chunks} == {"echt"}
    assert len({c.id for c in chunks}) == 1


def test_request_session_is_closed_while_the_answer_streams(
    chatbot: Chatbot, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An answer can stream for minutes: the request session must not keep a
    pooled connection in an open transaction meanwhile."""
    sessions: list[Session] = []
    in_transaction_while_streaming: list[bool] = []

    def tracked_db() -> Generator[Session]:
        with Session(test_engine) as session:
            sessions.append(session)
            yield session

    async def fake_stream(*_args: Any) -> AsyncGenerator[bytes]:
        in_transaction_while_streaming.extend(s.in_transaction() for s in sessions)
        delta = {"choices": [{"index": 0, "delta": {"content": "ok"}}]}
        yield f"data: {json.dumps(delta)}\n".encode()

    monkeypatch.setattr(openai_compat, "stream_kb_answer", fake_stream)
    fastapi_app.dependency_overrides[get_db] = tracked_db
    try:
        client = _openai_client(TestClient(fastapi_app), chatbot.token)
        list(
            client.chat.completions.create(
                model="default", messages=QUESTION, stream=True
            )
        )
    finally:
        fastapi_app.dependency_overrides.clear()

    assert sessions
    assert in_transaction_while_streaming == [False] * len(sessions)


@pytest.mark.usefixtures("chatbot")
def test_wrong_api_key_is_rejected(http_client: TestClient) -> None:
    client = _openai_client(http_client, "not-a-token")

    with pytest.raises(openai.AuthenticationError):
        client.chat.completions.create(model="default", messages=QUESTION)
