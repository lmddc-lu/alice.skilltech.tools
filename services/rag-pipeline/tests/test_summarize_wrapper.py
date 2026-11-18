"""Unit tests for the room-summary prompt shaping."""

from __future__ import annotations

import pytest

from pipeline_wrappers.summarize.summarizer import (
    InvalidSummaryReplyError,
    RoomSummary,
    UnknownSummaryLanguageError,
    parse_summary,
    render_summary_prompt,
    reply_text,
    summary_language,
    truncate_transcript,
)
from tests.conftest import StubChatMessage

TEMPLATE = "lang={language}\nroom={room_label}\nflags={flag_summary}\n{truncation_note}--\n{transcript}"
NOTE = "TRUNCATED\n"
FRENCH = "French"
LANGUAGES = {"fr": FRENCH}


def test_truncation_keeps_the_beginning_and_reports_it():
    text, truncated = truncate_transcript("abcdef", 4)
    assert (text, truncated) == ("abcd", True)
    assert truncate_transcript("abc", 4) == ("abc", False)


def test_prompt_mentions_truncation_only_when_cut():
    cut = render_summary_prompt(TEMPLATE, NOTE, "t", FRENCH, "Groupe 3", "none", True)
    whole = render_summary_prompt(
        TEMPLATE, NOTE, "t", FRENCH, "Groupe 3", "none", False
    )
    assert "TRUNCATED" in cut and "lang=French" in cut and "room=Groupe 3" in cut
    assert "TRUNCATED" not in whole
    assert whole.endswith("--\nt")


def test_summary_language_rejects_unknown_codes():
    assert summary_language("fr", LANGUAGES) == FRENCH
    with pytest.raises(UnknownSummaryLanguageError, match="'lb'"):
        summary_language("lb", LANGUAGES)


def test_reply_text_handles_empty_and_padded_replies():
    assert reply_text({"replies": []}) == ""
    assert reply_text({}) == ""
    assert (
        reply_text({"replies": [StubChatMessage("assistant", '  {"questions": []}  ')]})
        == '{"questions": []}'
    )


def test_parse_summary_reads_the_json_reply():
    reply = (
        '{"questions": ["Pourquoi ?"], "topics": ["Photosynthèse"], '
        '"difficulties": [], "flagged": [], "follow_up": ["Revoir PSII"]}'
    )
    assert parse_summary(reply) == RoomSummary(
        questions=["Pourquoi ?"],
        topics=["Photosynthèse"],
        difficulties=[],
        flagged=[],
        follow_up=["Revoir PSII"],
    )


def test_parse_summary_rejects_a_reply_cut_at_the_token_cap():
    with pytest.raises(InvalidSummaryReplyError, match="questions"):
        parse_summary('{"questions": ["Pourquoi')
