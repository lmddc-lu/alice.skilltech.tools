"""The chat route asks before sending a new message with personal data.

The pii-filter service is replaced by a fake ``redact_messages`` and only the
stream's first frame is read, so no model or LLM is involved.
"""

from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlmodel import Session

from app.api_v2.routes.chatbots import chat
from app.api_v2.routes.chatbots.chat import chat_with_chatbot_stream
from app.api_v2.routes.chatbots.schemas import ChatMessageIn, ChatRequest
from app.core.rate_limit import limiter
from app.models.enums import PiiChoice
from app.models.tables import Chatbot, KnowledgeBase, User
from app.services.pii_filter_service import DetectedPii, RedactedConversation
from app.services.rag_service import HayhooksMessage
from app.tests.supervised_factories import make_chatbot, make_request


@pytest.fixture(autouse=True)
def _limiter_off() -> Iterator[None]:
    limiter.enabled = False
    yield
    limiter.enabled = True


async def test_new_message_is_asked_about_and_earlier_choices_still_apply(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    chatbot = make_chatbot(db, test_user)
    chatbot.pii_filter_enabled = True
    db.add(chatbot)
    db.commit()

    seen_choices: list[list[PiiChoice]] = []

    async def fake_redact(
        messages: list[HayhooksMessage], choices: list[PiiChoice]
    ) -> RedactedConversation:
        seen_choices.append(choices)
        return RedactedConversation(
            messages=[
                {**m, "content": m["content"].replace("Kevin", "[PERSON_1]")}
                if m["role"] == "user" and choice == PiiChoice.MASK
                else m
                for m, choice in zip(messages, choices, strict=True)
            ],
            mapping={},
            to_confirm=[
                [DetectedPii(type="PERSON", surface="Kevin")]
                if m["role"] == "user"
                else []
                for m in messages
            ],
        )

    monkeypatch.setattr(chat, "redact_messages", fake_redact)
    monkeypatch.setattr(
        chat,
        "ensure_chatbot_ready",
        lambda _db, cb: KnowledgeBase(name="kb", user_id=cb.owner_id),
    )
    request = make_request("POST", {"chatbot_id": str(chatbot.id)}, {})
    history = [
        ChatMessageIn(role="user", content="I am Kevin", pii_choice=PiiChoice.KEEP),
        ChatMessageIn(role="assistant", content="Hi Kevin"),
    ]

    # the new message has no choice yet: refused with what was detected
    with pytest.raises(HTTPException) as exc:
        await chat_with_chatbot_stream(
            request,
            chatbot.id,
            ChatRequest(
                messages=[*history, ChatMessageIn(role="user", content="Kevin?")]
            ),
            db,
            test_user,
        )
    # the detail is a dict here, typed as str by FastAPI
    detail: object = exc.value.detail
    assert exc.value.status_code == 409
    assert detail == {
        "code": "pii_confirmation_required",
        "detected": [{"type": "PERSON", "surface": "Kevin"}],
    }

    # re-sent with a choice: streamed, and the first message keeps its own
    response = await chat_with_chatbot_stream(
        request,
        chatbot.id,
        ChatRequest(
            messages=[
                *history,
                ChatMessageIn(role="user", content="Kevin?", pii_choice=PiiChoice.MASK),
            ]
        ),
        db,
        test_user,
    )
    assert isinstance(response, StreamingResponse)
    assert seen_choices[-1] == [PiiChoice.KEEP, PiiChoice.MASK, PiiChoice.MASK]

    # the stream opens with the new message as the LLM receives it
    first = await anext(aiter(response.body_iterator))
    assert first == b'data: {"sent_content": "[PERSON_1]?"}\n'

    # only the request that went through counts as a chat request
    refreshed = db.get(Chatbot, chatbot.id)
    assert refreshed is not None
    db.refresh(refreshed)
    assert refreshed.chat_request_count == 1
