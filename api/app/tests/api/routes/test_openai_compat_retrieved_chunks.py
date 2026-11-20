"""Tests for ``include_retrieved_chunks`` on the non-streaming ``/v1/chat/completions``.

Hayhooks is stubbed: the stream yields one answer that cites only its first
source, and the session holds two retrieved chunks. Retrieval evaluation needs
every retrieved chunk in rank order, not only the cited ones.
"""

import json
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from app.api_v2.routes import openai_compat
from app.services.index_manifest import wire_config_for_manifest
from app.services.rag_service import HayhooksMessage, KbStreamTarget

SOURCES: list[dict[str, Any]] = [
    {
        "content": "ESPR introduces the digital product passport.",
        "score": 0.91,
        "document_id": "d1",
        "knowledge_only": False,
        "meta": {"filename": "a.pdf", "file_id": "moodle_file_1", "chunk_index": 3},
    },
    {
        "content": "REACH restricts substances of very high concern.",
        "score": 0.72,
        "document_id": "d2",
        "knowledge_only": False,
        "meta": {"filename": "b.pdf", "file_id": "moodle_file_2", "chunk_index": 0},
    },
]


@pytest.fixture(autouse=True)
def stub_hayhooks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_stream(*_args: Any) -> AsyncGenerator[bytes]:
        delta = {
            "choices": [{"delta": {"content": "The passport comes from ESPR [1]."}}]
        }
        yield f"data: {json.dumps(delta)}\n".encode()

    async def fake_sources(_session_id: str) -> list[dict[str, Any]]:
        return SOURCES

    monkeypatch.setattr(openai_compat, "stream_kb_answer", fake_stream)
    monkeypatch.setattr(openai_compat, "get_session_sources", fake_sources)


async def _respond(include_retrieved_chunks: bool) -> dict[str, Any]:
    inputs = openai_compat._AnswerInputs(
        chatbot_id=uuid.uuid4(),
        chatbot_name="echt",
        target=KbStreamTarget(
            index_name=str(uuid.uuid4()),
            embedding_config=wire_config_for_manifest(None),
            knowledge_only_file_ids=[],
        ),
        persona=None,
        cite_sources=True,
    )
    messages: list[HayhooksMessage] = [
        {"role": "user", "content": "Where does the passport come from?"}
    ]
    return await openai_compat._non_streaming_response(
        inputs, messages, "alice-test", include_retrieved_chunks
    )


async def test_returns_every_retrieved_chunk_in_rank_order() -> None:
    result = await _respond(include_retrieved_chunks=True)

    chunks = result["retrieved_chunks"]
    assert [c["file_id"] for c in chunks] == ["moodle_file_1", "moodle_file_2"]
    assert [c["id"] for c in chunks] == [1, 2]
    assert chunks[1]["content"] == SOURCES[1]["content"]
    # citations still hold only what the answer referenced
    assert [c["id"] for c in result["citations"]] == [1]


async def test_omits_retrieved_chunks_by_default() -> None:
    result = await _respond(include_retrieved_chunks=False)

    assert "retrieved_chunks" not in result
    assert [c["id"] for c in result["citations"]] == [1]
