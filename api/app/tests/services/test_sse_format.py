"""Tests for SSE framing and the unredacting chunk rewrite."""

import json

from pydantic import BaseModel

from app.services.pii_filter_service import StreamUnredactor
from app.services.sse_format import rewrite_openai_sse_chunk, sse_event


class _Payload(BaseModel):
    status: str
    count: int


def _chunk(*contents: str) -> str:
    return "\n".join(
        "data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": c}}]})
        for c in contents
    )


def _client_text(out: str) -> str:
    """The text a client renders from the content deltas in ``out``."""
    payloads = [
        json.loads(line.removeprefix("data: "))
        for line in out.split("\n")
        if line.startswith("data: {")
    ]
    return "".join(p["choices"][0]["delta"]["content"] for p in payloads)


def test_sse_event_is_named_and_terminated_by_a_blank_line() -> None:
    frame = sse_event("room", _Payload(status="open", count=2))
    assert frame == b'event: room\ndata: {"status":"open","count":2}\n\n'


def test_rewrite_restores_placeholders_for_client_and_keeps_them_for_storage() -> None:
    unredactor = StreamUnredactor({"[EMAIL_1]": "lea@example.lu"})
    rewrite = rewrite_openai_sse_chunk(
        _chunk("Send it to [EMAIL", "_1] today"), unredactor
    )
    # the split placeholder is held back until it completes
    assert rewrite.emitted == "Send it to lea@example.lu today"
    assert rewrite.stored == "Send it to [EMAIL_1] today"
    assert "lea@example.lu" in rewrite.out
    assert "[EMAIL_1]" not in rewrite.out


def test_rewrite_flushes_held_text_on_done_and_passes_other_lines() -> None:
    unredactor = StreamUnredactor({})
    rewrite = rewrite_openai_sse_chunk(
        _chunk("see [1") + "\n: comment\ndata: [DONE]", unredactor
    )
    assert rewrite.emitted == "see [1"
    assert rewrite.stored == "see [1"
    # the held text reaches the client as a content event before [DONE]
    assert _client_text(rewrite.out) == "see [1"
    assert rewrite.out.endswith("data: [DONE]\n")
    assert ": comment\n" in rewrite.out
