"""Prompt shaping and reply parsing for the room summary, free of haystack
imports so the logic is unit-testable without the ML stack."""

from typing import Any

from pydantic import BaseModel, ValidationError


class UnknownSummaryLanguageError(ValueError):
    pass


class InvalidSummaryReplyError(ValueError):
    pass


class RoomSummary(BaseModel):
    """The report kept for the teacher once the transcript is deleted. Passed
    to the generator as the response format, so the model must answer with
    exactly these fields; each is a list of short plain-text points, empty when
    there is nothing to report."""

    questions: list[str]
    topics: list[str]
    difficulties: list[str]
    flagged: list[str]
    follow_up: list[str]


def truncate_transcript(transcript: str, max_chars: int) -> tuple[str, bool]:
    """Keep the beginning of an over-long transcript. Returns the text and
    whether anything was cut."""
    if len(transcript) <= max_chars:
        return transcript, False
    return transcript[:max_chars], True


def summary_language(code: str, languages: dict[str, str]) -> str:
    """The prompt needs a language name, not a locale code.

    :raises UnknownSummaryLanguageError: for a code without configured settings.
    """
    try:
        return languages[code]
    except KeyError as exc:
        raise UnknownSummaryLanguageError(
            f"No summary language configured for {code!r}; known: {sorted(languages)}"
        ) from exc


def render_summary_prompt(
    template: str,
    truncation_note: str,
    transcript: str,
    language: str,
    room_label: str,
    flag_summary: str,
    truncated: bool,
) -> str:
    return template.format(
        language=language,
        room_label=room_label,
        flag_summary=flag_summary,
        transcript=transcript,
        truncation_note=truncation_note if truncated else "",
    )


def reply_text(result: dict[str, Any]) -> str:
    """The generator's first reply as stripped text, empty when it produced
    nothing."""
    replies = result.get("replies", [])
    if not replies:
        return ""
    text = getattr(replies[0], "text", None) or ""
    return str(text).strip()


def parse_summary(text: str) -> RoomSummary:
    """The generator's JSON reply as a RoomSummary.

    :raises InvalidSummaryReplyError: when the reply is not JSON of that shape,
        for example when the output was cut at the token cap.
    """
    try:
        return RoomSummary.model_validate_json(text)
    except ValidationError as exc:
        raise InvalidSummaryReplyError(
            f"Summary reply does not match RoomSummary: {exc}; reply: {text[:500]!r}"
        ) from exc
