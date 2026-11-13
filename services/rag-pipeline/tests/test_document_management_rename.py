"""Tests for rename_file: a file's new display name lands on its chunks only."""

from __future__ import annotations

import pytest
from qdrant_client import QdrantClient, models

INDEX = "kb"


def _chunk_meta(file_id: str, name: str, chunk_index: int) -> dict:
    return {
        "file_id": file_id,
        "filename": name,
        "file_name": name,
        "source": name,
        "chunk_index": chunk_index,
        "content_etag": "etag",
    }


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    # import inside the fixture so conftest stubs are installed first
    from pipeline_wrappers.document_management import operations

    qdrant = QdrantClient(":memory:")
    qdrant.create_collection(
        INDEX, vectors_config=models.VectorParams(size=2, distance="Cosine")
    )
    qdrant.upsert(
        INDEX,
        points=[
            models.PointStruct(
                id=point_id,
                vector=[1.0, 0.0],
                payload={"content": "text", "meta": _chunk_meta(file_id, name, i)},
            )
            for point_id, (file_id, name, i) in enumerate(
                [("a", "old.pdf", 0), ("a", "old.pdf", 1), ("b", "other.pdf", 0)]
            )
        ],
    )
    monkeypatch.setattr(operations, "_get_client", lambda: qdrant)
    return qdrant


def _metas(client: QdrantClient) -> dict[int, dict]:
    points, _ = client.scroll(INDEX, limit=10, with_payload=True)
    return {point.id: point.payload["meta"] for point in points}


def test_rename_sets_every_name_key_on_the_file_chunks_only(client):
    from pipeline_wrappers.document_management.operations import rename_file

    result = rename_file(INDEX, "a", "Syllabus 2026.pdf")

    assert result["success"] is True
    assert result["documents_renamed"] == 2
    metas = _metas(client)
    for point_id in (0, 1):
        assert metas[point_id] == _chunk_meta("a", "Syllabus 2026.pdf", point_id)
    assert metas[2] == _chunk_meta("b", "other.pdf", 0)


def test_rename_in_missing_collection_renames_nothing(client):
    from pipeline_wrappers.document_management.operations import rename_file

    result = rename_file("missing", "a", "new.pdf")

    assert result["success"] is True
    assert result["documents_renamed"] == 0
    assert not client.collection_exists("missing")
