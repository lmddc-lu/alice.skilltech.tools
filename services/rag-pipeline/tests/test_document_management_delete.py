"""Tests for delete_documents, focused on rename-proof file_id deletion.

Deleting by the stable meta.file_id must work even when a converter changed
the on-disk filename (so origin-filename matching would miss the chunks).
"""

from __future__ import annotations

from tests.conftest import StubDocument


def _delete_documents():
    # import inside the helper so conftest stubs are installed first
    from pipeline_wrappers.document_management.operations import delete_documents

    return delete_documents


class _FakeStore:
    # hybrid while the env default USE_SPARSE_EMBEDDINGS is false, so
    # responses must report the collection's layout, not the env
    use_sparse_embeddings = True

    def __init__(self, docs: list) -> None:
        self._docs = docs
        self.deleted_ids: list[str] = []

    def filter_documents(self, filters=None):
        if not filters:
            return list(self._docs)
        field, value = filters["field"], filters["value"]
        return [
            d
            for d in self._docs
            if field == "meta.file_id" and d.meta.get("file_id") == value
        ]

    def delete_documents(self, document_ids):
        self.deleted_ids.extend(document_ids)
        self._docs = [d for d in self._docs if d.id not in document_ids]


def test_delete_by_file_id_is_rename_proof():
    """The chunks' origin filename was renamed by the converter, but the
    stable file_id still matches and they are deleted."""
    delete_documents = _delete_documents()
    docs = [
        StubDocument(
            meta={
                "file_id": "moodle_file_34_170_21569",
                # converter renamed the file; origin filename no longer
                # matches the storage basename
                "dl_meta": {"meta": {"origin": {"filename": "converted.pdf"}}},
            },
            id="a",
        ),
        StubDocument(meta={"file_id": "moodle_file_34_170_21569"}, id="b"),
        StubDocument(meta={"file_id": "moodle_file_99_1_2"}, id="c"),
    ]
    store = _FakeStore(docs)

    result = delete_documents(store, file_ids=["moodle_file_34_170_21569"])

    assert result["success"] is True
    assert result["total_documents_removed"] == 2
    assert set(store.deleted_ids) == {"a", "b"}
    assert result["hybrid_search_enabled"] is True


def test_unknown_file_id_removes_nothing():
    delete_documents = _delete_documents()
    store = _FakeStore([StubDocument(meta={"file_id": "x"}, id="a")])

    result = delete_documents(store, file_ids=["does-not-exist"])

    assert result["success"] is True
    assert result["total_documents_removed"] == 0
    assert store.deleted_ids == []


def test_delete_by_flat_meta_filename():
    """Chunks whose flat meta.filename is a display name (e.g. Moodle's
    "Course > Activity > file.pdf") never match the docling origin filename;
    deleting by that name must still find them."""
    delete_documents = _delete_documents()
    docs = [
        StubDocument(
            meta={
                "filename": "Course > Activity > notes.pdf",
                "dl_meta": {"meta": {"origin": {"filename": "file_123_notes.pdf"}}},
            },
            id="a",
        ),
        StubDocument(meta={"filename": "other.pdf"}, id="b"),
    ]
    store = _FakeStore(docs)

    result = delete_documents(store, file_names=["Course > Activity > notes.pdf"])

    assert result["success"] is True
    assert result["total_documents_removed"] == 1
    assert store.deleted_ids == ["a"]


def test_delete_by_flat_meta_file_name_fallback():
    """Legacy chunks stamped only with file_name (no flat filename, no
    dl_meta) are still matched by name."""
    delete_documents = _delete_documents()
    docs = [
        StubDocument(meta={"file_name": "legacy.pdf"}, id="a"),
        StubDocument(meta={"file_name": "keep.pdf"}, id="b"),
    ]
    store = _FakeStore(docs)

    result = delete_documents(store, file_names=["legacy.pdf"])

    assert result["total_documents_removed"] == 1
    assert store.deleted_ids == ["a"]


def test_delete_requires_at_least_one_selector():
    delete_documents = _delete_documents()
    result = delete_documents(_FakeStore([]))

    assert result["success"] is False
    assert "No file_ids" in result["error"]


class _BrokenStore(_FakeStore):
    """Store whose per-file lookups fail (e.g. Qdrant connection error)."""

    def filter_documents(self, filters=None):
        raise ConnectionError("qdrant unreachable")


def test_per_file_failure_fails_the_call():
    """Callers key stale-chunk replacement and orphan cleanup on success,
    so per-file errors must not report success with leftover chunks."""
    delete_documents = _delete_documents()

    result = delete_documents(_BrokenStore([]), file_ids=["f-1"])

    assert result["success"] is False
    assert "qdrant unreachable" in result["error"]
    assert result["errors"] and len(result["errors"]) == 1


def _delete_index_with_client(monkeypatch, qdrant):
    # import inside the helper so conftest stubs are installed first
    from pipeline_wrappers.document_management import operations

    monkeypatch.setattr(operations, "_get_client", lambda: qdrant)
    return operations.delete_index


def _no_store(index_name):
    raise AssertionError(f"document store built for '{index_name}'")


def test_delete_missing_index_reports_it_and_creates_nothing(monkeypatch):
    """Building a document store would create the missing collection, so
    existence is checked on the raw client first."""
    from qdrant_client import QdrantClient

    qdrant = QdrantClient(":memory:")
    delete_index = _delete_index_with_client(monkeypatch, qdrant)

    result = delete_index(_no_store, None, {}, "missing", True, "Document")

    assert result["success"] is False
    assert result["error"] == "Index 'missing' does not exist"
    assert not qdrant.collection_exists("missing")
    # no collection, so no layout to report
    assert "hybrid_search_enabled" not in result


def test_delete_existing_index_reports_counts_and_drops_cache(monkeypatch):
    from qdrant_client import QdrantClient, models

    qdrant = QdrantClient(":memory:")
    qdrant.create_collection(
        "kb", vectors_config=models.VectorParams(size=2, distance="Cosine")
    )
    delete_index = _delete_index_with_client(monkeypatch, qdrant)
    store = _FakeStore([])
    cache = {"kb": store}

    result = delete_index(
        lambda index_name: cache[index_name],
        lambda ds, idx: {"success": True, "total_documents": 3, "total_files": 1},
        cache,
        "kb",
        True,
        "Document",
    )

    assert result["success"] is True
    assert (result["documents_deleted"], result["files_deleted"]) == (3, 1)
    assert not qdrant.collection_exists("kb")
    assert cache == {}
    assert result["hybrid_search_enabled"] is True


def test_delete_index_keeps_the_index_when_stats_fail(monkeypatch):
    from qdrant_client import QdrantClient, models

    qdrant = QdrantClient(":memory:")
    qdrant.create_collection(
        "kb", vectors_config=models.VectorParams(size=2, distance="Cosine")
    )
    delete_index = _delete_index_with_client(monkeypatch, qdrant)

    result = delete_index(
        lambda index_name: _FakeStore([]),
        lambda ds, idx: {"success": False, "error": "qdrant unreachable"},
        {},
        "kb",
        True,
        "Document",
    )

    assert result["success"] is False
    assert "qdrant unreachable" in result["error"]
    assert qdrant.collection_exists("kb")
