"""Shared citation-building logic for chat streaming endpoints."""

import json
import logging
import re
from typing import Any

from app.services.rag_service import get_session_sources

logger = logging.getLogger(__name__)

# A marker names one source id, a list or a range, in [] or 【】: [3], [3, 5],
# [2-4], 【3】. A [n](...) markdown link is not a marker. Same grammar as the
# chat frontend (frontend/src/app/core/citations.ts).
_ITEM = r"\d+(?:\s*[-–]\s*\d+)?"
_LIST = rf"{_ITEM}(?:\s*[,;]\s*{_ITEM})*"
_MARKER_RE = re.compile(rf"\[\s*({_LIST})\s*\](?!\()|【\s*({_LIST})\s*】")
_ITEM_RE = re.compile(r"(\d+)(?:\s*[-–]\s*(\d+))?")
# Spans that never hold citations: code blocks (an unclosed fence runs to the
# end), inline code, and math ($$...$$, $...$). Brackets there are code (a
# Python list, arr[1]) or LaTeX (\sqrt[3]{x}).
_NON_PROSE_SPAN_RE = re.compile(
    r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]+`|\$\$.*?\$\$|\$(?:\\.|[^$\\\n])*?\$",
    re.DOTALL,
)


def _cited_id_ranges(response_text: str) -> list[tuple[int, int]]:
    """Inclusive source id ranges the citation markers in ``response_text``
    name, outside code and math. A single id is a range of one."""
    prose = _NON_PROSE_SPAN_RE.sub(" ", response_text)
    ranges: list[tuple[int, int]] = []
    for marker in _MARKER_RE.finditer(prose):
        for item in _ITEM_RE.finditer(marker.group(1) or marker.group(2)):
            first = int(item.group(1))
            last = int(item.group(2) or item.group(1))
            ranges.append((first, last))
    return ranges


def _strip_heading_prefix(content: str, headings: list[str]) -> str:
    """Remove the section headings docling prepends to a chunk's text.

    Chunks are stored as ``chunker.contextualize(chunk)``, which joins the
    headings and the chunk text with newlines. Clients show the headings on
    their own, so the passage itself starts after them.
    """
    prefix = "".join(f"{heading}\n" for heading in headings)
    if prefix and content.startswith(prefix):
        return content[len(prefix) :]
    return content


def build_citations(
    sources: list[dict[str, Any]], response_text: str = ""
) -> list[dict[str, Any]]:
    """Build citation list from hayhooks sources.

    Each source id a citation marker names (see :func:`_cited_id_ranges`) maps
    to one citation. Only citations actually referenced in response_text are
    returned. Knowledge-only sources
    are never returned: the pipeline gave them no id, so their position is
    skipped and the other ids keep matching the prompt. ``content`` is the
    retrieved chunk text the LLM saw without its heading prefix, and
    ``headings`` its section path, so clients can show the original passage
    next to the citation marker.
    """
    citations: list[dict[str, Any]] = []
    for idx, source in enumerate(sources):
        if source["knowledge_only"]:
            continue
        meta = source.get("meta", {})
        headings = meta.get("headings", [])
        citations.append(
            {
                "id": idx + 1,
                "file_name": meta.get("filename", "unknown"),
                "file_id": meta.get("file_id"),
                "source_url": meta.get("source_url"),
                "score": source.get("score"),
                "headings": headings,
                "content": _strip_heading_prefix(source.get("content", ""), headings),
            }
        )

    if response_text:
        ranges = _cited_id_ranges(response_text)
        citations = [
            c
            for c in citations
            if any(first <= c["id"] <= last for first, last in ranges)
        ]

    return citations


def build_debug_chunks(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build the full retrieved-chunks payload for the admin/owner debug view.

    Unlike :func:`build_citations`, this returns *every* retrieved chunk with its
    raw text content, regardless of whether the LLM cited it in its answer.
    """
    chunks: list[dict[str, Any]] = []
    for idx, source in enumerate(sources):
        meta = source.get("meta", {})
        chunks.append(
            {
                "id": idx + 1,
                "content": source.get("content", ""),
                "score": source.get("score"),
                "document_id": source.get("document_id"),
                "file_name": meta.get("filename", "unknown"),
                "file_id": meta.get("file_id"),
                "source_url": meta.get("source_url"),
                "chunk_index": meta.get("chunk_index"),
                "total_chunks": meta.get("total_chunks"),
                "headings": meta.get("headings", []),
                "knowledge_only": source["knowledge_only"],
            }
        )
    return chunks


def _encode_event(payload: dict[str, Any]) -> bytes:
    """Encode a dict as a single SSE ``data:`` event."""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


async def fetch_and_encode_citations(
    source_doc_token: str, response_text: str = ""
) -> bytes | None:
    """Fetch sources for a session and return an encoded SSE citation event, or None."""
    try:
        sources = await get_session_sources(source_doc_token)
        if sources:
            citations = build_citations(sources, response_text)
            if not citations:
                return None
            return _encode_event({"citations": citations})
    except Exception as e:
        logger.error(f"Error fetching citations: {e}")
    return None


async def fetch_chat_trailer_events(
    source_doc_token: str,
    response_text: str = "",
    include_debug_chunks: bool = False,
) -> list[bytes]:
    """Fetch session sources once and build the trailing SSE events for a chat.

    Always yields a ``citations`` event (when any citation is referenced). When
    ``include_debug_chunks`` is set i.e. the requester is the chatbot owner or a
    platform admin also yields a ``debug_chunks`` event carrying every retrieved
    chunk's full text and retrieval metadata.
    """
    events: list[bytes] = []
    try:
        sources = await get_session_sources(source_doc_token)
        if not sources:
            return events

        citations = build_citations(sources, response_text)
        if citations:
            events.append(_encode_event({"citations": citations}))

        if include_debug_chunks:
            events.append(_encode_event({"debug_chunks": build_debug_chunks(sources)}))
    except Exception as e:
        logger.error(f"Error fetching chat trailer events: {e}")
    return events
