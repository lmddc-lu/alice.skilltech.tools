"""Unit tests for RAGPromptBuilder."""

from __future__ import annotations

import pytest

from tests.conftest import StubChatMessage, StubDocument


class FakeTokenCounter:
    """Counts one token per four characters of message content."""

    def count(self, messages, tools=None) -> int:
        return sum(len(m.content) for m in messages) // 4


class FakeCompactor:
    """Drops the oldest non-system messages until the counter fits the target.

    Records every call so tests can assert the budget the builder passed.
    """

    def __init__(self) -> None:
        self.calls: list[int] = []

    def compact(self, messages, target_tokens, token_counter):
        self.calls.append(target_tokens)
        if token_counter.count(messages) <= target_tokens:
            return None
        kept = list(messages)
        # index 0 is the system prompt, the last message is the current query
        while len(kept) > 2 and token_counter.count(kept) > target_tokens:
            del kept[1]
        return kept


@pytest.fixture
def builder_cls():
    """RAGPromptBuilder pre-bound to fakes so tests only pass templates."""
    from RAGPromptBuilder import RAGPromptBuilder

    def make(**kwargs):
        return RAGPromptBuilder(
            token_counter=FakeTokenCounter(),
            compactor=FakeCompactor(),
            prompt_token_budget=kwargs.pop("prompt_token_budget", 10_000),
            **kwargs,
        )

    return make


def _doc(content: str, **meta) -> StubDocument:
    return StubDocument(content=content, meta=meta)


def _history(turns: int, words: int) -> list[StubChatMessage]:
    text = "word " * words
    messages = []
    for i in range(turns):
        messages.append(StubChatMessage.from_user(f"question {i} {text}"))
        messages.append(StubChatMessage.from_assistant(f"answer {i} {text}"))
    return messages


class TestRAGPromptBuilder:
    def test_default_system_prompt_uses_helpful_assistant(self, builder_cls):
        builder = builder_cls()
        result = builder.run(knowledge_only_file_ids=[], query="hi")

        messages = result["prompt"]
        assert messages[0].role == "system"
        assert messages[-1].role == "user"
        assert "You are a helpful assistant." in messages[0].content

    def test_persona_is_injected_into_system_prompt(self, builder_cls):
        builder = builder_cls()
        result = builder.run(
            knowledge_only_file_ids=[],
            query="hi",
            system_prompt="You are a SCORM expert.",
        )

        assert "You are a SCORM expert." in result["prompt"][0].content
        # default fallback must not appear when persona is set
        assert "You are a helpful assistant." not in result["prompt"][0].content

    def test_cite_sources_true_includes_citation_rule(self, builder_cls):
        builder = builder_cls()
        result = builder.run(knowledge_only_file_ids=[], query="hi", cite_sources=True)
        assert "Cite them using [1], [2]" in result["prompt"][0].content

    def test_cite_sources_false_omits_citation_rule(self, builder_cls):
        builder = builder_cls()
        result = builder.run(knowledge_only_file_ids=[], query="hi", cite_sources=False)
        assert "cite them using" not in result["prompt"][0].content

    def test_documents_are_rendered_as_sources_with_index(self, builder_cls):
        builder = builder_cls()
        docs = [
            _doc("first chunk", file_name="a.pdf"),
            _doc("second chunk", file_name="b.pdf", headings=["Intro", "Goals"]),
        ]
        result = builder.run(
            knowledge_only_file_ids=[], query="What is X?", documents=docs
        )

        user_content = result["prompt"][-1].content
        assert '<source id="1" file="a.pdf"' in user_content
        assert '<source id="2" file="b.pdf"' in user_content
        assert "first chunk" in user_content
        assert "second chunk" in user_content
        assert 'section="Intro > Goals"' in user_content
        assert "What is X?" in user_content

    def test_bracketed_numbers_in_sources_are_rewritten_outside_code(self, builder_cls):
        # A paper's own reference numbers would read as source ids to cite.
        builder = builder_cls()
        doc = _doc(
            "As shown [12], [3, 5] and 【7】. Code arr[1], `x[2]`.\n"
            "```python\ny = [4]\n```",
            file_name="paper.pdf",
        )
        result = builder.run(knowledge_only_file_ids=[], query="q", documents=[doc])

        user_content = result["prompt"][-1].content
        assert "As shown (12), (3, 5) and (7)." in user_content
        assert "Code arr[1], `x[2]`." in user_content
        assert "y = [4]" in user_content
        # the stored source keeps its text, citations show the original passage
        assert doc.content.startswith("As shown [12]")

    def test_knowledge_only_sources_have_no_id_and_no_file(self, builder_cls):
        builder = builder_cls()
        docs = [
            _doc("secret chunk", file_name="secret.pdf", file_id="f-secret"),
            _doc("open chunk", file_name="open.pdf", file_id="f-open"),
        ]
        result = builder.run(
            knowledge_only_file_ids=["f-secret"], query="q", documents=docs
        )

        user_content = result["prompt"][-1].content
        assert "<source>\nsecret chunk" in user_content
        assert "secret.pdf" not in user_content
        # the citable source keeps its position as id
        assert '<source id="2" file="open.pdf"' in user_content
        assert [c["id"] for c in result["citations"]] == [2]

    def test_no_documents_renders_no_context_message(self, builder_cls):
        builder = builder_cls()
        result = builder.run(knowledge_only_file_ids=[], query="hi", documents=[])
        assert "No context available." in result["prompt"][-1].content

    def test_conversation_history_is_inserted_between_system_and_user(
        self, builder_cls
    ):
        builder = builder_cls()
        history = [
            StubChatMessage("user", "earlier question"),
            StubChatMessage("assistant", "earlier answer"),
        ]
        result = builder.run(
            knowledge_only_file_ids=[], query="follow up", conversation_history=history
        )

        roles = [m.role for m in result["prompt"]]
        assert roles == ["system", "user", "assistant", "user"]
        assert result["prompt"][1].content == "earlier question"
        assert result["prompt"][2].content == "earlier answer"

    def test_citations_have_one_based_indices(self, builder_cls):
        builder = builder_cls()
        docs = [
            _doc(
                "a", file_name="a.pdf", chunk_index=0, total_chunks=2, headings=["H1"]
            ),
            _doc("b", source="b.txt"),  # falls back to source then unknown
        ]
        result = builder.run(knowledge_only_file_ids=[], query="q", documents=docs)

        cites = result["citations"]
        assert len(cites) == 2
        assert cites[0]["id"] == 1
        assert cites[0]["file_name"] == "a.pdf"
        assert cites[0]["chunk_index"] == 0
        assert cites[0]["total_chunks"] == 2
        assert cites[0]["headings"] == ["H1"]
        assert cites[1]["id"] == 2
        assert cites[1]["file_name"] == "b.txt"
        assert cites[1]["headings"] == []

    def test_custom_rag_template_is_honoured(self, builder_cls):
        builder = builder_cls()
        result = builder.run(
            knowledge_only_file_ids=[],
            query="q",
            documents=[_doc("c1")],
            rag_template="Q: {{ query }} || COUNT: {{ documents | length }}",
        )
        assert result["prompt"][-1].content == "Q: q || COUNT: 1"


class TestHistoryWindow:
    def test_history_within_budget_is_kept_whole(self, builder_cls):
        builder = builder_cls(prompt_token_budget=10_000)
        history = _history(turns=3, words=20)
        result = builder.run(
            knowledge_only_file_ids=[], query="latest?", conversation_history=history
        )

        messages = result["prompt"]
        assert len(messages) == 1 + len(history) + 1
        assert "question 0" in messages[1].content

    def test_oldest_turns_are_dropped_when_over_budget(self, builder_cls):
        builder = builder_cls(prompt_token_budget=700)
        # each turn is ~250 tokens with the fake counter; six turns cannot fit
        history = _history(turns=6, words=100)
        result = builder.run(
            knowledge_only_file_ids=[],
            query="latest?",
            conversation_history=history,
            system_prompt="You are a SCORM expert.",
        )

        messages = result["prompt"]
        assert messages[0].role == "system"
        assert "You are a SCORM expert." in messages[0].content
        assert messages[-1].role == "user"
        assert "latest?" in messages[-1].content
        assert len(messages) < 1 + len(history) + 1
        assert not any("question 0" in m.content for m in messages)
        # the newest history turn survives
        assert any("question 5" in m.content for m in messages)
        assert builder.compactor.calls == [700]

    def test_budget_is_passed_to_compactor_even_when_nothing_dropped(self, builder_cls):
        builder = builder_cls(prompt_token_budget=1234)
        builder.run(knowledge_only_file_ids=[], query="hi")
        assert builder.compactor.calls == [1234]
