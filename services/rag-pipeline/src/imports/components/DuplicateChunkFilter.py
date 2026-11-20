from typing import Any

from haystack import component
from haystack.dataclasses import Document


def unique_chunks(documents: list[Document], limit: int) -> list[Document]:
    """The first ``limit`` documents in rank order whose text is not identical
    to a higher-ranked document's text.

    The same file attached in several places is indexed once per copy, so its
    chunks come back several times under different file_ids.
    """
    seen: set[str | None] = set()
    unique: list[Document] = []
    for document in documents:
        if document.content in seen:
            continue
        seen.add(document.content)
        unique.append(document)
        if len(unique) == limit:
            break
    return unique


@component
class DuplicateChunkFilter:
    """Drop retrieved chunks whose text repeats a higher-ranked chunk, keeping
    at most ``top_k``. ``top_k`` is a run argument because the pipeline is
    shared across requests."""

    @component.output_types(documents=list[Document])
    def run(self, documents: list[Document], top_k: int) -> dict[str, Any]:
        return {"documents": unique_chunks(documents, top_k)}
