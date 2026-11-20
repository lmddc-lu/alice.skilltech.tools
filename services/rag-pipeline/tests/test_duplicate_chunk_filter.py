"""Tests for dropping retrieved chunks with repeated text."""

from __future__ import annotations

from tests.conftest import StubDocument


def _chunk(file_id: str, content: str) -> StubDocument:
    return StubDocument(content=content, meta={"file_id": file_id})


def test_keeps_first_copy_in_rank_order_up_to_top_k():
    from DuplicateChunkFilter import DuplicateChunkFilter

    documents = [
        _chunk("course_1_copy", "same"),
        _chunk("course_2_copy", "same"),
        _chunk("other", "different"),
        _chunk("third", "third"),
    ]

    result = DuplicateChunkFilter().run(documents, top_k=2)

    assert [doc.meta["file_id"] for doc in result["documents"]] == [
        "course_1_copy",
        "other",
    ]
