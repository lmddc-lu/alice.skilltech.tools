"""Tests for replacing retrieved chunks with small whole documents."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.conftest import StubDocument


class CharTokenCounter:
    """Counts one token per character of message content, so budgets read
    as text lengths."""

    def count(self, messages, tools=None) -> int:
        return sum(len(m.content) for m in messages)


TOKEN_COUNTER = CharTokenCounter()


def _chunk(
    file_id: str | None,
    content: str,
    total_chunks: int,
    chunk_index: int = 0,
    score: float | None = 0.5,
) -> StubDocument:
    return StubDocument(
        id=f"{file_id}-{chunk_index}",
        content=content,
        meta={
            "file_id": file_id,
            "chunk_index": chunk_index,
            "total_chunks": total_chunks,
            "headings": [f"Section {chunk_index}"],
        },
        score=score,
    )


@pytest.fixture
def expand():
    from full_documents import expand_small_documents

    return expand_small_documents


class TestExpandSmallDocuments:
    def test_file_chunks_replace_chunk_in_order_as_separate_sources(self, expand):
        retrieved_a1 = _chunk("a", "a1", 3, chunk_index=1, score=0.9)
        retrieved_a2 = _chunk("a", "a2", 3, chunk_index=2, score=0.4)
        chunks = [retrieved_a1, _chunk("b", "b1", 1), retrieved_a2]
        stored_a = [
            _chunk("a", f"a{i}", 3, chunk_index=i, score=None) for i in range(3)
        ]

        result = expand(chunks, {"a": stored_a}, 100, TOKEN_COUNTER)

        # each chunk keeps its own id, index and headings so it stays citable
        assert [doc.content for doc in result] == ["a0", "a1", "a2", "b1"]
        assert [doc.meta["chunk_index"] for doc in result[:3]] == [0, 1, 2]
        assert result[1].meta["headings"] == ["Section 1"]
        # only the chunks that were retrieved carry a score
        assert [doc.score for doc in result[:3]] == [None, 0.9, 0.4]

    def test_document_too_large_for_budget_keeps_its_chunks(self, expand):
        chunks = [_chunk("a", "a1", 2), _chunk("a", "a2", 2, chunk_index=1)]
        stored_a = [_chunk("a", "x" * 25, 2), _chunk("a", "x" * 25, 2, chunk_index=1)]

        result = expand(chunks, {"a": stored_a}, 20, TOKEN_COUNTER)

        assert result == chunks

    def test_room_is_reserved_for_remaining_chunks(self, expand):
        # the whole of "a" (10) fits alone, but not next to "b" (10) in 15
        chunks = [_chunk("a", "a1", 2), _chunk("b", "b" * 10, 1)]
        stored_a = [_chunk("a", "a" * 5, 2), _chunk("a", "a" * 5, 2, chunk_index=1)]

        result = expand(chunks, {"a": stored_a}, 15, TOKEN_COUNTER)

        assert result == chunks

    def test_files_without_chunks_are_left_alone(self, expand):
        chunks = [_chunk("a", "a1", 2), _chunk(None, "n1", 2)]

        result = expand(chunks, {}, 100, TOKEN_COUNTER)

        assert result == chunks


class TestExpandableFileChunkCounts:
    def test_keeps_multi_chunk_files_within_the_limit(self):
        from SmallDocumentExpander import expandable_file_chunk_counts

        chunks = [
            _chunk("single", "s", 1),
            _chunk("small", "m", 3),
            _chunk("large", "l", 30),
            _chunk(None, "n", 3),
        ]

        assert expandable_file_chunk_counts(chunks, 20) == {"small": 3}


def _record(file_id: str, chunk_index: int, content: str) -> SimpleNamespace:
    return SimpleNamespace(
        payload={
            "id": f"{file_id}-{chunk_index}",
            "content": content,
            "meta": {"file_id": file_id, "chunk_index": chunk_index, "total_chunks": 2},
        }
    )


class TestSmallDocumentExpander:
    def test_run_reads_documents_back_in_chunk_order(self):
        from SmallDocumentExpander import SmallDocumentExpander

        expander = SmallDocumentExpander(
            qdrant_url="qdrant",
            qdrant_timeout=1,
            index_name="kb",
            sources_token_budget=100,
            token_counter=TOKEN_COUNTER,
            max_chunks=20,
        )
        scroll_calls: list[dict] = []

        def scroll(**kwargs):
            scroll_calls.append(kwargs)
            records = [_record("a", 1, "a2"), _record("a", 0, "a1")]
            return records, None

        expander.client = SimpleNamespace(scroll=scroll)

        result = expander.run([_chunk("a", "a2", 2, chunk_index=1)])

        assert [doc.content for doc in result["documents"]] == ["a1", "a2"]
        assert [doc.id for doc in result["documents"]] == ["a-0", "a-1"]
        assert scroll_calls[0]["collection_name"] == "kb"
        assert scroll_calls[0]["limit"] == 2
        assert scroll_calls[0]["with_vectors"] is False
