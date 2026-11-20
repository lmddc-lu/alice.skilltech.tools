"""Replace retrieved chunks with their whole document when it is small."""

from haystack.dataclasses import ChatMessage, Document
from haystack.token_counters import TokenCounter


def document_tokens(document: Document, token_counter: TokenCounter) -> int:
    """Estimated token count of a retrieved document's text.

    :raises ValueError: when the document has no text, which a chunk read
        from the index always has.
    """
    if document.content is None:
        raise ValueError(f"Retrieved document {document.id} has no content")
    return text_tokens(document.content, token_counter)


def text_tokens(text: str, token_counter: TokenCounter) -> int:
    """Estimated token count of ``text`` as it would sit in a prompt."""
    return token_counter.count([ChatMessage.from_user(text)])


def with_retrieved_scores(
    file_chunks: list[Document], retrieved: list[Document]
) -> list[Document]:
    """Copies of ``file_chunks`` carrying the retrieval score of the chunks
    that were retrieved, matched by document id. Chunks that were not
    retrieved have no score."""
    scores = {doc.id: doc.score for doc in retrieved}
    return [
        Document(
            id=chunk.id,
            content=chunk.content,
            meta=chunk.meta,
            score=scores.get(chunk.id),
        )
        for chunk in file_chunks
    ]


def expand_small_documents(
    chunks: list[Document],
    file_chunks: dict[str, list[Document]],
    sources_token_budget: int,
    token_counter: TokenCounter,
) -> list[Document]:
    """Return the retrieved chunks with small documents expanded in place.

    Chunks are walked in rank order. At the first chunk of a file listed in
    ``file_chunks``, all of the file's chunks replace that chunk, in document
    order, when they fit the budget left after the sources kept so far and
    every remaining chunk of other files. The file's later retrieved chunks
    are then dropped, since the expansion contains them. A file that does not
    fit at its first chunk keeps its retrieved chunks as they are.

    The document goes in as consecutive chunks rather than one joined text so
    each chunk keeps its own source id, and a citation points at the passage
    it comes from.

    Every retrieved chunk stays in the result, as itself or inside its
    document, so expansion never pushes a retrieved chunk out. The budget
    only limits expansion: chunks alone may exceed it.

    :param file_chunks: every stored chunk of each expandable file, in chunk
        order, keyed by file_id.
    """
    result: list[Document] = []
    expanded: set[str] = set()
    considered: set[str] = set()

    for position, chunk in enumerate(chunks):
        file_id = chunk.meta.get("file_id")
        if file_id in expanded:
            continue

        if file_id in file_chunks and file_id not in considered:
            considered.add(file_id)
            remaining = [
                other
                for other in chunks[position + 1 :]
                if other.meta.get("file_id") != file_id
                and other.meta.get("file_id") not in expanded
            ]
            whole = file_chunks[file_id]
            used = sum(
                document_tokens(doc, token_counter)
                for doc in [*result, *remaining, *whole]
            )
            if used <= sources_token_budget:
                file_retrieved = [c for c in chunks if c.meta.get("file_id") == file_id]
                result.extend(with_retrieved_scores(whole, file_retrieved))
                expanded.add(file_id)
                continue

        result.append(chunk)

    return result
