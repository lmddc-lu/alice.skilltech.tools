"""Tests for the room summary caller and its renderers."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from app.models.enums import (
    FlagCategory,
    FlagSeverity,
    InterfaceLanguage,
    RoomMessageRole,
    RoomSummaryErrorCode,
)
from app.models.tables import RoomFlag, RoomMessage
from app.services.summary_service import (
    RoomSummary,
    SummaryGenerationError,
    render_flag_summary,
    render_transcript,
    summarize_transcript,
)


def _install_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    real_client = httpx.AsyncClient

    def factory(timeout: httpx.Timeout) -> httpx.AsyncClient:
        return real_client(timeout=timeout, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def _msg(role: RoomMessageRole, content: str) -> RoomMessage:
    return RoomMessage(room_id=uuid.uuid4(), seq=1, role=role, content=content)


def _flag(severity: FlagSeverity, details: str, dismissed: bool) -> RoomFlag:
    return RoomFlag(
        room_id=uuid.uuid4(),
        category=FlagCategory.PERSONAL_DATA,
        severity=severity,
        detector="pii-filter",
        details=details,
        dismissed_at=datetime.now(UTC) if dismissed else None,
    )


def test_render_transcript_labels_roles() -> None:
    text = render_transcript(
        [
            _msg(RoomMessageRole.STUDENT, "q"),
            _msg(RoomMessageRole.TEACHER, "note"),
            _msg(RoomMessageRole.ASSISTANT, "a"),
        ]
    )
    assert text == "Student: q\nTeacher: note\nAssistant: a"


def test_render_flag_summary_counts_undismissed_only() -> None:
    assert render_flag_summary([]) == "No content was flagged in this conversation."
    text = render_flag_summary(
        [
            _flag(
                FlagSeverity.MEDIUM,
                '[{"type": "EMAIL", "score": 0.99, "masked": true}]',
                False,
            ),
            _flag(
                FlagSeverity.HIGH,
                '[{"type": "IBAN", "score": 0.9, "masked": true}]',
                False,
            ),
            _flag(
                FlagSeverity.LOW,
                '[{"type": "FIRSTNAME", "score": 0.8, "masked": null}]',
                True,
            ),
        ]
    )
    assert text == (
        "2 message(s) flagged for personal data (severity: high x1, medium x1); "
        "entity types: EMAIL, IBAN."
    )


async def test_summarize_returns_text_and_sends_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "result": {
                    "success": True,
                    "summary": {
                        "questions": ["Wann?"],
                        "topics": ["Wiener Kongress"],
                        "difficulties": [],
                        "flagged": [],
                        "follow_up": ["Daten wiederholen"],
                    },
                    "truncated": False,
                }
            },
        )

    _install_transport(monkeypatch, handler)
    out = await summarize_transcript(
        "Student: hi", InterfaceLanguage.DE, "Gruppe 1", "none"
    )
    assert out == RoomSummary(
        questions=["Wann?"],
        topics=["Wiener Kongress"],
        difficulties=[],
        flagged=[],
        follow_up=["Daten wiederholen"],
    )
    assert seen["path"] == "/summarize/run"
    assert seen["body"] == {
        "transcript": "Student: hi",
        "language": "de",
        "room_label": "Gruppe 1",
        "flag_summary": "none",
    }


@pytest.mark.parametrize(
    ("handler", "code"),
    [
        (
            lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow")),
            RoomSummaryErrorCode.LLM_TIMEOUT,
        ),
        (
            lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")),
            RoomSummaryErrorCode.LLM_UNAVAILABLE,
        ),
        (
            lambda r: httpx.Response(500, text="boom"),
            RoomSummaryErrorCode.LLM_UNAVAILABLE,
        ),
        (
            lambda r: httpx.Response(504, text="gateway"),
            RoomSummaryErrorCode.LLM_TIMEOUT,
        ),
        (
            lambda r: httpx.Response(200, json={"unexpected": 1}),
            RoomSummaryErrorCode.LLM_UNAVAILABLE,
        ),
        (
            lambda r: httpx.Response(
                200,
                json={
                    "result": {"success": False, "summary": None, "truncated": False}
                },
            ),
            RoomSummaryErrorCode.LLM_EMPTY,
        ),
    ],
)
async def test_summarize_maps_failures_to_codes(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
    code: RoomSummaryErrorCode,
) -> None:
    _install_transport(monkeypatch, handler)
    with pytest.raises(SummaryGenerationError) as exc:
        await summarize_transcript("t", InterfaceLanguage.FR, "Room 1", "none")
    assert exc.value.code == code
