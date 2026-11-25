import json
from typing import Any

import pytest

from app.services import citation_service
from app.services.citation_service import (
    build_citations,
    build_debug_chunks,
    fetch_and_encode_citations,
)

_ChunkMeta = dict[str, str | int | list[str] | None]


def _source(
    idx: int, *, content: str = "chunk text", knowledge_only: bool = False
) -> dict[str, str | float | bool | _ChunkMeta]:
    return {
        "content": content,
        "score": 0.9 - idx * 0.1,
        "document_id": f"doc-{idx}",
        "knowledge_only": knowledge_only,
        "meta": {
            "filename": f"file-{idx}.pdf",
            "file_id": f"f-{idx}",
            "source_url": f"https://moodle.example/mod/{idx}",
            "chunk_index": idx,
            "total_chunks": 5,
            "headings": ["Section", f"Sub {idx}"],
        },
    }


class TestBuildCitations:
    def test_includes_chunk_text_of_cited_sources(self) -> None:
        # The chunk text is what the chat UI shows when hovering a citation.
        sources = [
            _source(0, content="first passage"),
            _source(1, content="second passage"),
        ]

        citations = build_citations(sources, response_text="answer [2]")

        assert len(citations) == 1
        assert citations[0]["id"] == 2
        assert citations[0]["file_name"] == "file-1.pdf"
        assert citations[0]["source_url"] == "https://moodle.example/mod/1"
        assert citations[0]["content"] == "second passage"

    def test_splits_docling_heading_prefix_from_content(self) -> None:
        # Stored chunks are docling's contextualize() output: headings, then text.
        sources = [_source(0, content="Section\nSub 0\nfirst passage")]

        citations = build_citations(sources, response_text="answer [1]")

        assert citations[0]["headings"] == ["Section", "Sub 0"]
        assert citations[0]["content"] == "first passage"

    def test_never_cites_knowledge_only_sources(self) -> None:
        # The pipeline gives knowledge-only sources no id; the other ids keep
        # their position so they still match the prompt.
        sources = [_source(0, knowledge_only=True), _source(1)]

        citations = build_citations(sources, response_text="answer [1][2]")

        assert [c["id"] for c in citations] == [2]
        assert citations[0]["file_id"] == "f-1"

    def test_reads_lists_and_ranges(self) -> None:
        sources = [_source(i) for i in range(6)]

        citations = build_citations(sources, response_text="a [1, 3]. b 【5】. c [4-5]")

        assert [c["id"] for c in citations] == [1, 3, 4, 5]

    def test_ignores_brackets_in_code_math_and_links(self) -> None:
        # A Python list, indexing, a LaTeX optional argument and a markdown
        # link are not citations, even when an id with that number exists.
        sources = [_source(i) for i in range(4)]
        response_text = (
            "Use `arr[1]`.\n```python\nx = [2, 3]\n```\n"
            "Root $\\sqrt[3]{x}$, see [4](https://example.com). Claim [4]."
        )

        citations = build_citations(sources, response_text=response_text)

        assert [c["id"] for c in citations] == [4]

    def test_tolerates_missing_content(self) -> None:
        citations = build_citations(
            [{"score": None, "meta": {}, "knowledge_only": False}], response_text="[1]"
        )

        assert citations[0]["content"] == ""
        assert citations[0]["headings"] == []


class TestFetchAndEncodeCitations:
    async def test_encodes_cited_sources_as_one_sse_event(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def fake_sources(_session_id: str) -> list[dict[str, Any]]:
            return [_source(0), _source(1)]

        monkeypatch.setattr(citation_service, "get_session_sources", fake_sources)

        event = await fetch_and_encode_citations("session-1", "answer [2]")

        assert event is not None
        text = event.decode()
        assert text.startswith("data: ")
        assert text.endswith("\n\n")
        citations = json.loads(text.removeprefix("data: "))["citations"]
        assert [c["id"] for c in citations] == [2]


class TestBuildDebugChunks:
    def test_returns_every_chunk_with_full_content_regardless_of_citation(self) -> None:
        # Unlike citations, debug chunks ignore what the LLM referenced: all
        # retrieved chunks are returned so the owner/admin can inspect retrieval.
        sources = [_source(0), _source(1), _source(2)]

        chunks = build_debug_chunks(sources)

        assert len(chunks) == 3
        assert [c["id"] for c in chunks] == [1, 2, 3]
        assert chunks[0]["content"] == "chunk text"
        assert chunks[0]["file_name"] == "file-0.pdf"
        assert chunks[0]["chunk_index"] == 0
        assert chunks[0]["total_chunks"] == 5
        assert chunks[0]["headings"] == ["Section", "Sub 0"]
        assert chunks[0]["score"] == 0.9

    def test_tolerates_missing_meta(self) -> None:
        chunks = build_debug_chunks(
            [{"content": "bare", "score": None, "knowledge_only": False}]
        )

        assert chunks[0]["file_name"] == "unknown"
        assert chunks[0]["headings"] == []
        assert chunks[0]["chunk_index"] is None

    def test_debug_chunks_not_filtered_by_response_text(self) -> None:
        # build_citations drops uncited entries; build_debug_chunks keeps them.
        sources = [_source(0), _source(1)]

        citations = build_citations(sources, response_text="see [1] only")
        chunks = build_debug_chunks(sources)

        assert {c["id"] for c in citations} == {1}
        assert {c["id"] for c in chunks} == {1, 2}
