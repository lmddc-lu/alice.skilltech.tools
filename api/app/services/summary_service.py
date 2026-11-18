"""End-of-room summaries through the Hayhooks ``summarize`` pipeline.

The API has no LLM client of its own; generation stays in the rag-pipeline
service where the model configuration lives. This module renders the redacted
transcript and the flag counts into the pipeline's inputs and maps failures to
``RoomSummaryErrorCode`` so the sweep can decide what to do.
"""

import logging
from collections import Counter

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.models.enums import (
    FlagCategory,
    InterfaceLanguage,
    RoomMessageRole,
    RoomSummaryErrorCode,
)
from app.models.tables import RoomFlag, RoomMessage, SessionRoom
from app.services.supervised_service import parse_flag_details

logger = logging.getLogger(__name__)

# Read stays under the 90 s ceiling of the proxies between the services.
_TIMEOUT = httpx.Timeout(connect=10.0, read=80.0, write=30.0, pool=10.0)

_ROLE_LABELS: dict[str, str] = {
    RoomMessageRole.STUDENT: "Student",
    RoomMessageRole.ASSISTANT: "Assistant",
    RoomMessageRole.TEACHER: "Teacher",
}


class SummaryGenerationError(Exception):
    def __init__(self, code: RoomSummaryErrorCode, detail: str) -> None:
        super().__init__(f"{code.value}: {detail}")
        self.code = code
        self.detail = detail


class RoomSummary(BaseModel):
    """The report kept for the teacher once the transcript is deleted, as the
    pipeline's structured output returns it. Each field is a list of short
    plain-text points in the session language, empty when there is nothing to
    report."""

    questions: list[str]
    topics: list[str]
    difficulties: list[str]
    flagged: list[str]
    follow_up: list[str]


def parse_room_summary(summary: str) -> RoomSummary:
    return RoomSummary.model_validate_json(summary)


class _SummarizeWire(BaseModel):
    success: bool
    summary: RoomSummary | None
    truncated: bool


class _RunResponseWire(BaseModel):
    result: _SummarizeWire


def room_label(room: SessionRoom) -> str:
    return room.name if room.name else f"Room {room.position}"


def render_transcript(messages: list[RoomMessage]) -> str:
    """One line per message, role first, in transcript order."""
    return "\n".join(f"{_ROLE_LABELS[m.role]}: {m.content}" for m in messages)


def render_flag_summary(flags: list[RoomFlag]) -> str:
    """A sentence the summary prompt can repeat without inventing detail.
    Counts undismissed flags only; entity types come from the stored details."""
    active = [f for f in flags if f.dismissed_at is None]
    if not active:
        return "No content was flagged in this conversation."
    by_category = Counter(
        FlagCategory(f.category).value.replace("_", " ") for f in active
    )
    by_severity = Counter(f.severity for f in active)
    entity_types = sorted(
        {entity.type for flag in active for entity in parse_flag_details(flag.details)}
    )
    parts = [
        f"{count} message(s) flagged for {category}"
        for category, count in sorted(by_category.items())
    ]
    severities = ", ".join(
        f"{severity} x{count}" for severity, count in sorted(by_severity.items())
    )
    types = ", ".join(entity_types) if entity_types else "unspecified"
    return f"{'; '.join(parts)} (severity: {severities}); entity types: {types}."


async def summarize_transcript(
    transcript: str, language: InterfaceLanguage, label: str, flag_summary: str
) -> RoomSummary:
    """Ask the pipeline for the room summary.

    :raises SummaryGenerationError: with ``llm_timeout`` when the pipeline did
        not answer in time, ``llm_unavailable`` when it could not be reached or
        failed or returned a reply that is not a RoomSummary, ``llm_empty``
        when it answered without text.
    """
    payload = {
        "transcript": transcript,
        "language": language.value,
        "room_label": label,
        "flag_summary": flag_summary,
    }
    url = f"{settings.HAYSTACK_INFERENCE_URL}/summarize/run"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            wire = _RunResponseWire.model_validate(response.json())
    except httpx.TimeoutException as exc:
        raise SummaryGenerationError(
            RoomSummaryErrorCode.LLM_TIMEOUT, f"POST {url} timed out: {exc}"
        ) from exc
    except httpx.HTTPStatusError as exc:
        code = (
            RoomSummaryErrorCode.LLM_TIMEOUT
            if exc.response.status_code == 504
            else RoomSummaryErrorCode.LLM_UNAVAILABLE
        )
        raise SummaryGenerationError(
            code,
            f"POST {url} returned {exc.response.status_code}: {exc.response.text[:500]}",
        ) from exc
    except httpx.HTTPError as exc:
        raise SummaryGenerationError(
            RoomSummaryErrorCode.LLM_UNAVAILABLE, f"POST {url} failed: {exc}"
        ) from exc
    except ValidationError as exc:
        raise SummaryGenerationError(
            RoomSummaryErrorCode.LLM_UNAVAILABLE,
            f"POST {url} returned an unexpected body: {exc}",
        ) from exc

    if not wire.result.success or wire.result.summary is None:
        raise SummaryGenerationError(
            RoomSummaryErrorCode.LLM_EMPTY, f"POST {url} produced no summary text"
        )
    if wire.result.truncated:
        logger.info(
            "Room summary generated from a truncated transcript",
            extra={"room_label": label, "transcript_chars": len(transcript)},
        )
    return wire.result.summary
