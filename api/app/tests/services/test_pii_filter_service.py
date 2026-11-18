"""Tests for the pii-filter-service client and response un-redaction.

The pii-filter model service is stubbed with an httpx.MockTransport so the
tests never touch the network or load the model.
"""

from collections.abc import Callable
from typing import NoReturn

import httpx
import pytest
from fastapi import HTTPException

from app.models.enums import PiiChoice
from app.services import pii_filter_service
from app.services.pii_filter_service import (
    DetectedPii,
    EntityScore,
    RedactedText,
    StreamUnredactor,
    redact_messages,
    redact_text,
    redact_text_with_entities,
)
from app.services.rag_service import HayhooksMessage


def _install_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    """Make pii_filter_service build AsyncClients backed by `handler`."""
    real_client = httpx.AsyncClient

    def factory() -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def _redact_handler(request: httpx.Request) -> httpx.Response:
    """Stub /redact: replace an email-looking string and return its mapping."""
    if request.url.path == "/redact":
        return httpx.Response(
            200,
            json={
                "redacted_text": "contact [EMAIL_1]",
                "entities": [],
                "mapping": {"[EMAIL_1]": "jean@lmddc.lu"},
            },
        )
    return httpx.Response(404)


# --- redact_text ------------------------------------------------------------


async def test_redacts_pii_and_returns_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_transport(monkeypatch, _redact_handler)
    out, mapping = await redact_text("contact jean@lmddc.lu", PiiChoice.MASK)
    assert out == "contact [EMAIL_1]"
    assert mapping == {"[EMAIL_1]": "jean@lmddc.lu"}


async def test_blank_text_short_circuits(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_request: httpx.Request) -> NoReturn:
        raise AssertionError("PII service should not be called for blank text")

    _install_transport(monkeypatch, boom)
    out, mapping = await redact_text("   ", PiiChoice.MASK)
    assert out == "   "
    assert mapping == {}


async def test_request_sends_text_to_redact_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"redacted_text": "ok", "entities": [], "mapping": {}}
        )

    _install_transport(monkeypatch, handler)
    await redact_text("my name is Romain", PiiChoice.MASK)
    assert seen["path"] == "/redact"
    assert seen["body"] == {"text": "my name is Romain", "redact_types": None}

    await redact_text("my name is Romain", PiiChoice.KEEP)
    assert seen["body"] == {
        "text": "my name is Romain",
        "redact_types": ["CREDIT_CARD", "IBAN_CODE", "LU_NATIONAL_ID"],
    }


async def test_fails_closed_when_service_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreachable(_request: httpx.Request) -> NoReturn:
        raise httpx.ConnectError("connection refused")

    _install_transport(monkeypatch, unreachable)
    with pytest.raises(HTTPException) as exc:
        await redact_text("contact jean@lmddc.lu", PiiChoice.MASK)
    assert exc.value.status_code == 502


async def test_fails_closed_on_service_http_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def server_error(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    _install_transport(monkeypatch, server_error)
    with pytest.raises(HTTPException) as exc:
        await redact_text("contact jean@lmddc.lu", PiiChoice.MASK)
    assert exc.value.status_code == 502


# --- redact_text_with_entities ----------------------------------------------


async def test_entities_are_returned_without_surface_forms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "redacted_text": "[FIRSTNAME_1] lives at [ADDRESS_1]",
                "entities": [
                    {
                        "type": "FIRSTNAME",
                        "start": 0,
                        "end": 4,
                        "score": 0.91,
                        "surface": "Léa",
                    },
                    {
                        "type": "ADDRESS",
                        "start": 14,
                        "end": 30,
                        "score": 0.96,
                        "surface": "14 rue des Bains",
                    },
                ],
                "mapping": {
                    "[FIRSTNAME_1]": "Léa",
                    "[ADDRESS_1]": "14 rue des Bains",
                },
            },
        )

    _install_transport(monkeypatch, handler)
    out = await redact_text_with_entities(
        "Léa lives at 14 rue des Bains", PiiChoice.MASK
    )
    assert out.text == "[FIRSTNAME_1] lives at [ADDRESS_1]"
    assert out.entities == [
        EntityScore(type="FIRSTNAME", score=0.91, masked=True),
        EntityScore(type="ADDRESS", score=0.96, masked=True),
    ]
    # the surface forms only travel in the mapping, never on the entities
    assert all(not hasattr(e, "surface") for e in out.entities)


async def test_always_masked_types_are_never_asked_about(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "redacted_text": "Kevin [IBAN_CODE_1]",
                "entities": [
                    {
                        "type": "PERSON",
                        "start": 0,
                        "end": 5,
                        "score": 0.9,
                        "surface": "Kevin",
                    },
                    {
                        "type": "IBAN_CODE",
                        "start": 6,
                        "end": 30,
                        "score": 1.0,
                        "surface": "LU28 0019 4006 4475 0000",
                    },
                ],
                "mapping": {"[IBAN_CODE_1]": "LU28 0019 4006 4475 0000"},
            },
        )

    _install_transport(monkeypatch, handler)
    out = await redact_text_with_entities(
        "Kevin LU28 0019 4006 4475 0000", PiiChoice.KEEP
    )
    assert out.to_confirm == [DetectedPii(type="PERSON", surface="Kevin")]
    # kept: the name reaches the LLM, the IBAN never does
    assert out.entities == [
        EntityScore(type="PERSON", score=0.9, masked=False),
        EntityScore(type="IBAN_CODE", score=1.0, masked=True),
    ]


async def test_blank_text_returns_no_entities(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_request: httpx.Request) -> NoReturn:
        raise AssertionError("PII service should not be called for blank text")

    _install_transport(monkeypatch, boom)
    out = await redact_text_with_entities("", PiiChoice.MASK)
    assert out.text == ""
    assert out.mapping == {}
    assert out.entities == []


async def test_fails_closed_on_malformed_service_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def malformed(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "shape"})

    _install_transport(monkeypatch, malformed)
    with pytest.raises(HTTPException) as exc:
        await redact_text_with_entities("contact jean@lmddc.lu", PiiChoice.MASK)
    assert exc.value.status_code == 502


# --- redact_messages --------------------------------------------------------


def _redacted(text: str, mapping: dict[str, str]) -> RedactedText:
    return RedactedText(text=text, mapping=mapping, entities=[], to_confirm=[])


async def test_redact_messages_applies_each_message_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, PiiChoice]] = []

    async def fake_redact(text: str, choice: PiiChoice) -> RedactedText:
        seen.append((text, choice))
        return _redacted(text, {})

    monkeypatch.setattr(pii_filter_service, "redact_text_with_entities", fake_redact)
    messages: list[HayhooksMessage] = [
        {"role": "user", "content": "I am Kevin"},
        {"role": "assistant", "content": "hi"},
        {"role": "user", "content": "and Luca"},
    ]
    await redact_messages(messages, [PiiChoice.KEEP, PiiChoice.MASK, PiiChoice.MASK])
    assert seen == [("I am Kevin", PiiChoice.KEEP), ("and Luca", PiiChoice.MASK)]


async def test_redact_messages_only_touches_user_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_transport(monkeypatch, _redact_handler)
    messages: list[HayhooksMessage] = [
        {"role": "system", "content": "you are a helpful assistant jean@lmddc.lu"},
        {"role": "user", "content": "contact jean@lmddc.lu"},
        {"role": "assistant", "content": "sure, jean@lmddc.lu noted"},
    ]
    result = await redact_messages(messages, [PiiChoice.MASK] * len(messages))
    out, mapping = result.messages, result.mapping

    assert out[1]["content"] == "contact [EMAIL_1]"
    assert out[0]["content"] == messages[0]["content"]
    assert out[2]["content"] == messages[2]["content"]
    assert mapping == {"[EMAIL_1]": "jean@lmddc.lu"}
    # input not mutated in place
    assert messages[1]["content"] == "contact jean@lmddc.lu"


async def test_redact_messages_no_user_messages_is_noop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(_request: httpx.Request) -> NoReturn:
        raise AssertionError("PII service should not be called with no user messages")

    _install_transport(monkeypatch, boom)
    messages: list[HayhooksMessage] = [{"role": "assistant", "content": "hi"}]
    result = await redact_messages(messages, [PiiChoice.MASK])
    assert result.messages == messages
    assert result.mapping == {}


async def test_redact_messages_renumbers_collisions_globally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Each message is redacted independently and both get a local [EMAIL_1];
    # the second must be renumbered to [EMAIL_2] in the conversation namespace.
    async def fake_redact(text: str, _choice: PiiChoice) -> RedactedText:
        if "jean" in text:
            return _redacted("contact [EMAIL_1]", {"[EMAIL_1]": "jean@lmddc.lu"})
        if "marie" in text:
            return _redacted("ping [EMAIL_1]", {"[EMAIL_1]": "marie@lmddc.lu"})
        return _redacted(text, {})

    monkeypatch.setattr(pii_filter_service, "redact_text_with_entities", fake_redact)
    messages: list[HayhooksMessage] = [
        {"role": "user", "content": "contact jean@lmddc.lu"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "and marie@lmddc.lu"},
    ]
    result = await redact_messages(messages, [PiiChoice.MASK] * len(messages))
    out, mapping = result.messages, result.mapping
    assert out[0]["content"] == "contact [EMAIL_1]"
    assert out[2]["content"] == "ping [EMAIL_2]"
    assert mapping == {
        "[EMAIL_1]": "jean@lmddc.lu",
        "[EMAIL_2]": "marie@lmddc.lu",
    }


async def test_redact_messages_same_surface_shares_global_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_redact(_text: str, _choice: PiiChoice) -> RedactedText:
        return _redacted("x [EMAIL_1]", {"[EMAIL_1]": "jean@lmddc.lu"})

    monkeypatch.setattr(pii_filter_service, "redact_text_with_entities", fake_redact)
    messages: list[HayhooksMessage] = [
        {"role": "user", "content": "jean@lmddc.lu first"},
        {"role": "user", "content": "jean@lmddc.lu again"},
    ]
    result = await redact_messages(messages, [PiiChoice.MASK] * len(messages))
    out, mapping = result.messages, result.mapping
    # Same surface in both messages -> same placeholder, single map entry.
    assert out[0]["content"] == "x [EMAIL_1]"
    assert out[1]["content"] == "x [EMAIL_1]"
    assert mapping == {"[EMAIL_1]": "jean@lmddc.lu"}


# --- StreamUnredactor -------------------------------------------------------


def test_unredactor_replaces_complete_placeholder() -> None:
    u = StreamUnredactor({"[LASTNAME_1]": "DUPONT"})
    assert u.feed("Your name is [LASTNAME_1].") + u.flush() == "Your name is DUPONT."


def test_unredactor_handles_placeholder_split_across_chunks() -> None:
    u = StreamUnredactor({"[LASTNAME_1]": "DUPONT"})
    out = ""
    for tok in ["Hello ", "[LAST", "NAME", "_1", "]", "!"]:
        out += u.feed(tok)
    out += u.flush()
    assert out == "Hello DUPONT!"


def test_unredactor_passthrough_without_mapping() -> None:
    u = StreamUnredactor({})
    out = "".join(u.feed(t) for t in ["a", "[B", "C]"]) + u.flush()
    assert out == "a[BC]"


def test_unredactor_leaves_citation_markers() -> None:
    u = StreamUnredactor({"[LASTNAME_1]": "DUPONT"})
    out = u.feed("see [1] and [LASTNAME_1]") + u.flush()
    assert out == "see [1] and DUPONT"


def test_unredactor_reads_mapping_lazily() -> None:
    # The map is populated after the unredactor is constructed (redaction runs
    # just before the first response chunk).
    mapping: dict[str, str] = {}
    u = StreamUnredactor(mapping)
    mapping["[LASTNAME_1]"] = "DUPONT"
    assert u.feed("hi [LASTNAME_1]") + u.flush() == "hi DUPONT"


def test_unredactor_flushes_unclosed_tail() -> None:
    # If the stream ends mid-placeholder, emit the held text verbatim.
    u = StreamUnredactor({"[LASTNAME_1]": "DUPONT"})
    assert u.feed("end [LASTNA") == "end "
    assert u.flush() == "[LASTNA"


def test_unredactor_tracks_restored_keys_only() -> None:
    # `restored` records which placeholders were swapped (keys, not PII values),
    # for privacy-safe audit logging.
    u = StreamUnredactor({"[LASTNAME_1]": "DUPONT", "[EMAIL_1]": "a@b.lu"})
    u.feed("hi [LASTNAME_1], not [UNKNOWN_9]")
    u.flush()
    assert u.restored == {"[LASTNAME_1]"}
