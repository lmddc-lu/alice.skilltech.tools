"""Tests for splitting a chat request into the question and its history."""

from __future__ import annotations

import pytest

from pipeline_wrappers.rag_query.chat_messages import (
    NoUserMessageError,
    split_question_and_history,
)


def test_question_never_lands_in_history_after_a_trailing_message():
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "What is RAG?"},
        {"role": "assistant", "content": "Retrieval augmented generation."},
        {"role": "user", "content": "And its limits?"},
        {"role": "assistant", "content": ""},
    ]

    question, history = split_question_and_history(messages)

    assert question == "And its limits?"
    assert history == [
        {"role": "user", "content": "What is RAG?"},
        {"role": "assistant", "content": "Retrieval augmented generation."},
    ]


def test_single_user_message_has_empty_history():
    question, history = split_question_and_history([{"role": "user", "content": "Hi"}])
    assert (question, history) == ("Hi", [])


def test_request_without_user_message_is_rejected():
    with pytest.raises(NoUserMessageError, match="'system', 'assistant'"):
        split_question_and_history(
            [
                {"role": "system", "content": "persona"},
                {"role": "assistant", "content": "Hello"},
            ]
        )
