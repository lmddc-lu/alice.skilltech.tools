import time
from collections import Counter
from typing import Any

from config import QDRANT_WRITE_MAX_ATTEMPTS, QDRANT_WRITE_RETRY_BACKOFF
from full_documents import expand_small_documents
from haystack import component
from haystack.dataclasses import Document
from haystack.token_counters import TokenCounter
from loguru import logger
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ResponseHandlingException
from qdrant_client.models import FieldCondition, Filter, MatchAny, Record


def expandable_file_chunk_counts(
    chunks: list[Document], max_chunks: int
) -> dict[str, int]:
    """Chunk count of each retrieved file worth fetching whole, by file_id.

    A file qualifies when it has more than one chunk (a single chunk is
    already the whole document) and at most ``max_chunks``. Chunks without a
    file_id cannot be looked up and never qualify.
    """
    counts: dict[str, int] = {}
    for chunk in chunks:
        file_id = chunk.meta.get("file_id")
        total_chunks = chunk.meta.get("total_chunks")
        if file_id and total_chunks and 1 < total_chunks <= max_chunks:
            counts[file_id] = total_chunks
    return counts


def file_chunks_from_records(records: list[Record]) -> dict[str, list[Document]]:
    """Each file's stored chunks as documents in chunk order, keyed by file_id."""
    by_file: dict[str, list[Document]] = {}
    for record in records:
        payload = record.payload or {}
        document = Document(
            id=payload["id"], content=payload["content"], meta=payload["meta"]
        )
        by_file.setdefault(document.meta["file_id"], []).append(document)
    return {
        file_id: sorted(documents, key=lambda doc: doc.meta["chunk_index"])
        for file_id, documents in by_file.items()
    }


def whole_document_count(
    documents: list[Document], chunk_counts: dict[str, int]
) -> int:
    """Number of files in ``chunk_counts`` whose every chunk is among
    ``documents``."""
    present = Counter(doc.meta.get("file_id") for doc in documents)
    return sum(
        1 for file_id, count in chunk_counts.items() if present[file_id] == count
    )


@component
class SmallDocumentExpander:
    """Replace retrieved chunks with their whole document when it is small.

    See ``expand_small_documents`` for the selection rule. A whole document is
    the file's stored chunks read back from the collection without vectors.
    """

    def __init__(
        self,
        *,
        qdrant_url: str,
        qdrant_timeout: int,
        index_name: str,
        sources_token_budget: int,
        token_counter: TokenCounter,
        max_chunks: int,
    ):
        self.client = QdrantClient(url=qdrant_url, timeout=qdrant_timeout)
        self.index_name = index_name
        self.sources_token_budget = sources_token_budget
        self.token_counter = token_counter
        self.max_chunks = max_chunks

    @component.output_types(documents=list[Document])
    def run(self, documents: list[Document]) -> dict[str, Any]:
        counts = expandable_file_chunk_counts(documents, self.max_chunks)
        if not counts:
            return {"documents": documents}

        records = self._fetch_chunks(list(counts), sum(counts.values()))
        expanded = expand_small_documents(
            documents,
            file_chunks_from_records(records),
            self.sources_token_budget,
            self.token_counter,
        )
        whole = whole_document_count(expanded, counts)
        logger.info(
            f"Small document expansion on index={self.index_name}: "
            f"{len(documents)} chunks -> {len(expanded)} sources, "
            f"{whole} whole documents of {len(counts)} candidates"
        )
        return {"documents": expanded}

    def _fetch_chunks(self, file_ids: list[str], limit: int) -> list[Record]:
        """Read the stored chunks of ``file_ids``, payload only.

        ``limit`` is the files' total chunk count, so one scroll page holds
        them all. Retries the same stale keep-alive connection errors as
        ingestion writes, then raises the last one.
        """
        scroll_filter = Filter(
            must=[FieldCondition(key="meta.file_id", match=MatchAny(any=file_ids))]
        )
        last_error: ResponseHandlingException | None = None
        for attempt in range(1, QDRANT_WRITE_MAX_ATTEMPTS + 1):
            try:
                records, _ = self.client.scroll(
                    collection_name=self.index_name,
                    scroll_filter=scroll_filter,
                    limit=limit,
                    with_payload=["id", "content", "meta"],
                    with_vectors=False,
                )
                return records
            except ResponseHandlingException as e:
                last_error = e
                if attempt < QDRANT_WRITE_MAX_ATTEMPTS:
                    logger.warning(
                        f"Qdrant read of small documents on index={self.index_name} "
                        f"failed on attempt {attempt}/{QDRANT_WRITE_MAX_ATTEMPTS}, "
                        f"retrying: {e}"
                    )
                    time.sleep(QDRANT_WRITE_RETRY_BACKOFF * attempt)
        if last_error is None:
            raise ValueError(
                f"QDRANT_WRITE_MAX_ATTEMPTS must be at least 1, got {QDRANT_WRITE_MAX_ATTEMPTS}"
            )
        raise last_error
