import re
from typing import Any

from config import CHAT_SYSTEM_TEMPLATE, RAG_USER_TEMPLATE
from haystack import component
from haystack.dataclasses import ChatMessage, Document
from haystack.hooks.compaction import Compactor
from haystack.token_counters import TokenCounter
from history_window import fit_messages_to_budget
from jinja2 import Template

# Bracketed numbers in source text, like a paper's own reference numbers
# ([12], [3, 5], [2-4], 【7】), use the syntax the LLM cites source ids with.
# Not after a word character, so indexing like arr[1] stays as written.
_ITEM = r"\d+(?:\s*[-–]\s*\d+)?"
_LIST = rf"{_ITEM}(?:\s*[,;]\s*{_ITEM})*"
_SOURCE_MARKER_RE = re.compile(rf"(?<!\w)(?:\[\s*({_LIST})\s*\]|【\s*({_LIST})\s*】)")
# Code blocks (an unclosed fence runs to the end) and inline code, kept as written.
_CODE_SPAN_RE = re.compile(r"(```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]+`)", re.DOTALL)


def rewrite_source_markers(text: str) -> str:
    """Rewrite bracketed numbers outside code to parentheses, "[12]" to "(12)",
    so the LLM cannot copy them as source ids."""
    parts = _CODE_SPAN_RE.split(text)
    return "".join(
        part
        if i % 2 == 1
        else _SOURCE_MARKER_RE.sub(lambda m: f"({m.group(1) or m.group(2)})", part)
        for i, part in enumerate(parts)
    )


def with_rewritten_markers(documents: list[Any]) -> list[Document]:
    """Copies of ``documents`` whose text went through
    :func:`rewrite_source_markers`, for the prompt only: stored session
    sources keep the original text.

    :raises ValueError: when a document has no text, which a chunk read from
        the index always has.
    """
    copies = []
    for doc in documents:
        if doc.content is None:
            raise ValueError(f"Retrieved document {doc.id} has no content")
        copies.append(
            Document(
                id=doc.id,
                content=rewrite_source_markers(doc.content),
                meta=doc.meta,
                score=doc.score,
            )
        )
    return copies


@component
class RAGPromptBuilder:
    """Build prompts with conversation history and document context.

    The assembled messages are windowed to ``prompt_token_budget`` before they
    leave this component: the oldest history turns are dropped first, the
    system prompt and the current query (with its retrieved sources) never are.
    """

    def __init__(
        self,
        system_template: str | None = None,
        rag_template: str | None = None,
        *,
        token_counter: TokenCounter,
        compactor: Compactor,
        prompt_token_budget: int,
    ):
        self.default_system_template = system_template or CHAT_SYSTEM_TEMPLATE
        self.default_rag_template = rag_template or RAG_USER_TEMPLATE
        self.token_counter = token_counter
        self.compactor = compactor
        self.prompt_token_budget = prompt_token_budget

    @component.output_types(prompt=list[ChatMessage], citations=list[dict[str, Any]])
    def run(
        self,
        query: str,
        knowledge_only_file_ids: list[str],
        documents: list[Any] | None = None,
        conversation_history: list[ChatMessage] | None = None,
        session_id: str | None = None,
        system_prompt: str | None = None,
        rag_template: str | None = None,
        cite_sources: bool = True,
    ) -> dict[str, Any]:
        """Build messages with system prompt, history, and current query.

        :param system_prompt: persona text rendered into the system template as
            ``persona``. Not used as a raw system message.
        :param cite_sources: include citation instructions in the system prompt.
        :param knowledge_only_file_ids: files whose sources are rendered without
            an id or file name and left out of ``citations``.
        """
        active_rag_template = rag_template or self.default_rag_template

        system_template = Template(self.default_system_template)
        rendered_system = system_template.render(
            persona=system_prompt or "", cite_sources=cite_sources
        )

        messages = [ChatMessage.from_system(rendered_system)]

        if conversation_history:
            messages.extend(conversation_history)

        docs = documents or []

        template = Template(active_rag_template)
        knowledge_only = set(knowledge_only_file_ids)
        current_query = template.render(
            documents=with_rewritten_markers(docs),
            query=query,
            knowledge_only_file_ids=knowledge_only,
        )

        messages.append(ChatMessage.from_user(current_query))
        messages = fit_messages_to_budget(
            messages, self.prompt_token_budget, self.token_counter, self.compactor
        )

        # citations are 1-indexed to match source ids in the prompt
        citations = []
        for i, doc in enumerate(docs):
            meta = doc.meta if hasattr(doc, "meta") else {}
            if meta.get("file_id") in knowledge_only:
                continue
            citations.append(
                {
                    "id": i + 1,
                    "file_name": meta.get("file_name", meta.get("source", "unknown")),
                    "chunk_index": meta.get("chunk_index"),
                    "total_chunks": meta.get("total_chunks"),
                    "headings": meta.get("headings", []),
                }
            )

        return {"prompt": messages, "citations": citations}
