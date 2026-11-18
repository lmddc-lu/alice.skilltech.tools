"""Server-sent event framing shared by the streaming endpoints.

Two framings coexist. The chat streams forward OpenAI-style ``data:`` lines
(one JSON chunk per line, read line by line by the chat page). The
supervised-session event streams use named events (``event: X`` followed by a
``data:`` JSON line and a blank line) so the browser ``EventSource`` can
dispatch them by name.
"""

import json
from typing import Any

from pydantic import BaseModel

from app.services.pii_filter_service import StreamUnredactor


def sse_event(event: str, data: BaseModel) -> bytes:
    """One named event carrying a JSON document."""
    body = data.model_dump_json()
    return f"event: {event}\ndata: {body}\n\n".encode()


def content_event(content: str) -> str:
    """A minimal OpenAI-style ``data:`` line carrying one content delta.

    Used to emit text the unredactor was still holding when the upstream
    stream ends, so the final placeholder is not dropped."""
    payload = {"choices": [{"index": 0, "delta": {"content": content}}]}
    return "data: " + json.dumps(payload, ensure_ascii=False)


def openai_sse_content(text: str) -> str:
    """The content deltas of an OpenAI-style SSE chunk, joined. Non-content
    lines, ``[DONE]`` and unparsable payloads contribute nothing."""
    contents: list[str] = []
    for raw_line in text.strip().split("\n"):
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[len("data:") :].strip()
        if payload == "[DONE]":
            continue
        try:
            parsed: dict[str, Any] = json.loads(payload)
            delta = parsed.get("choices", [{}])[0].get("delta", {})
            content = delta.get("content", "")
        except (json.JSONDecodeError, IndexError):
            continue
        if content:
            contents.append(content)
    return "".join(contents)


class ChunkRewrite(BaseModel):
    """Result of passing one upstream chunk through the unredactor.

    ``out`` is what goes to the client, ``emitted`` the content deltas as the
    client sees them (placeholders restored), ``stored`` the deltas as the LLM
    produced them (placeholders kept), which is what a transcript may keep."""

    out: str
    emitted: str
    stored: str


def rewrite_openai_sse_chunk(text: str, unredactor: StreamUnredactor) -> ChunkRewrite:
    """Rewrite every content delta in an OpenAI-style SSE chunk through the
    unredactor. Non-content lines pass through; ``[DONE]`` flushes the
    unredactor's held text first."""
    out = ""
    emitted: list[str] = []
    stored: list[str] = []
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if not line.startswith("data:"):
            out += raw_line + "\n"
            continue
        payload = line[len("data:") :].strip()
        if payload == "[DONE]":
            tail = unredactor.flush()
            if tail:
                emitted.append(tail)
                out += content_event(tail) + "\n"
            out += "data: [DONE]\n"
            continue
        try:
            parsed: dict[str, Any] = json.loads(payload)
            delta = parsed.get("choices", [{}])[0].get("delta", {})
            content = delta.get("content", "")
        except (json.JSONDecodeError, IndexError):
            out += raw_line + "\n"
            continue
        if content:
            stored.append(content)
            restored = unredactor.feed(content)
            delta["content"] = restored
            emitted.append(restored)
            out += "data: " + json.dumps(parsed, ensure_ascii=False) + "\n"
        else:
            out += raw_line + "\n"
    return ChunkRewrite(out=out, emitted="".join(emitted), stored="".join(stored))
