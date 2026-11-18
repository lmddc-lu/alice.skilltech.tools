"""PII redaction via the pii-filter model service (services/pii-filter).

Used by chatbots with ``pii_filter_enabled=True`` and by supervised rooms to
strip personal data out of user messages *before* they are forwarded to the LLM. The service runs
Presidio with a multilingual GLiNER model for names and free-form PII and
validated patterns for structured PII (email, IBAN, credit card, ...), and
returns the text with each entity replaced by a ``[TYPE_N]`` placeholder, plus
a ``{placeholder: surface}`` map.

The user decides what happens to most detections: a message with personal data
is first refused with ``pii_confirmation_required`` and the detected words, then
re-sent with a ``PiiChoice``. ``mask`` redacts every detection; ``keep`` redacts
only ``ALWAYS_MASKED_TYPES``, which are never left to the user.

The placeholder map lets us reverse the redaction on the way back: if the LLM
echoes a placeholder in its response, ``StreamUnredactor`` swaps the original
value back in for the user (who already owns their own PII). The LLM itself
never sees the raw data.

Fails closed: if the service is unreachable while the filter is enabled, we
raise rather than silently forwarding unredacted PII to the LLM. Opting into the
filter means PII must never leak, even at the cost of the request failing.
"""

import asyncio
import logging
import re
import time
from collections.abc import Callable

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.models.enums import PiiChoice
from app.services.rag_service import HayhooksMessage

logger = logging.getLogger(__name__)

# The model runs on GPU in prod; keep a generous timeout for CPU/cold starts.
_TIMEOUT = 30.0

# A redaction placeholder: [TYPE_N], e.g. [PERSON_1], [EMAIL_ADDRESS_2]. The
# type is uppercase letters/underscores, followed by _<digits>.
PLACEHOLDER_RE = re.compile(r"\[[A-Z][A-Z0-9_]*_\d+\]")

# Name reported to teachers as the detector behind a personal-data flag.
PII_DETECTOR_NAME = "pii-filter"

# Redacted whatever the user chooses. They come from validated patterns (IBAN
# checksum, Luhn, matricule format), so they are almost never false positives,
# and they do the most harm when leaked.
ALWAYS_MASKED_TYPES = frozenset({"IBAN_CODE", "CREDIT_CARD", "LU_NATIONAL_ID"})

# Code of the 409 that asks the user to choose a PiiChoice for their message.
PII_CONFIRMATION_REQUIRED = "pii_confirmation_required"


class _PiiEntityWire(BaseModel):
    """One entity as the pii-filter service reports it (its RedactResponse)."""

    type: str
    start: int
    end: int
    score: float
    surface: str


class _PiiRedactResponseWire(BaseModel):
    redacted_text: str
    entities: list[_PiiEntityWire]
    mapping: dict[str, str]


class DetectedPii(BaseModel):
    """A detection the user is asked about: its type and the words found.

    Only ever returned to the person who typed the message, in the
    confirmation request; never stored."""

    type: str
    surface: str


class EntityScore(BaseModel):
    """Entity type and confidence of one detection, without the detected text.

    This is the only entity shape that leaves this module, so a flag built
    from it can never carry personal data by accident. ``masked`` says whether
    the detection was replaced by a placeholder (False: it reached the LLM as
    typed); None on flags stored before this was recorded."""

    type: str
    score: float
    masked: bool | None


class RedactedText(BaseModel):
    """Result of redacting one string: the redacted text, the placeholder to
    surface mapping needed to un-redact the LLM's answer, the entity types that
    were found (redacted or not), and the detections the user decides about."""

    text: str
    mapping: dict[str, str]
    entities: list[EntityScore]
    to_confirm: list[DetectedPii]


class RedactedConversation(BaseModel):
    """Result of redacting a conversation: the messages with conversation-wide
    placeholders, their mapping, and per message (same order) the detections
    the user decides about."""

    messages: list[HayhooksMessage]
    mapping: dict[str, str]
    to_confirm: list[list[DetectedPii]]


def redact_types_for(choice: PiiChoice) -> list[str] | None:
    """The entity types the pii-filter service replaces for ``choice``; None
    means every detected type."""
    if choice == PiiChoice.MASK:
        return None
    return sorted(ALWAYS_MASKED_TYPES)


def is_masked_type(entity_type: str, choice: PiiChoice) -> bool:
    """Whether the pii-filter service replaces ``entity_type`` for ``choice``."""
    redact_types = redact_types_for(choice)
    return redact_types is None or entity_type in redact_types


def pii_confirmation_http_error(detected: list[DetectedPii]) -> HTTPException:
    """The 409 that asks the user whether to mask or keep ``detected``."""
    return HTTPException(
        status_code=409,
        detail={
            "code": PII_CONFIRMATION_REQUIRED,
            "detected": [d.model_dump() for d in detected],
        },
    )


def _remap(mapping: dict[str, str]) -> Callable[[re.Match[str]], str]:
    """Build a re.sub replacement that swaps each placeholder via `mapping`,
    leaving unknown placeholders untouched."""

    def repl(m: re.Match[str]) -> str:
        return mapping.get(m.group(0), m.group(0))

    return repl


async def redact_text_with_entities(text: str, choice: PiiChoice) -> RedactedText:
    """Redact PII in a single string via the pii-filter service, as ``choice``
    asks.

    Returns the text unchanged with no mapping and no entities when there is
    nothing to scan. Raises HTTPException(502) if the service is unreachable
    or answers with something that is not a RedactResponse."""
    if not text or not text.strip():
        return RedactedText(text=text, mapping={}, entities=[], to_confirm=[])

    start = time.perf_counter()
    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{settings.PII_FILTER_URL}/redact",
                json={"text": text, "redact_types": redact_types_for(choice)},
                timeout=_TIMEOUT,
            )
            response.raise_for_status()
            wire = _PiiRedactResponseWire.model_validate(response.json())
    except (httpx.TimeoutException, httpx.ConnectError) as exc:
        # Fail closed: never forward unredacted PII when the filter is on.
        logger.error("PII filter service unavailable: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="PII filter is enabled but unavailable; chat blocked to "
            "avoid leaking personal data.",
        )
    except httpx.HTTPStatusError as exc:
        logger.error("PII filter service returned an error: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="PII filter failed to process the message; chat blocked.",
        )
    except ValidationError as exc:
        logger.error("PII filter service returned an invalid response: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="PII filter returned an unreadable response; chat blocked.",
        )

    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info("PII redaction took %.1f ms (%d chars)", elapsed_ms, len(text))
    return RedactedText(
        text=wire.redacted_text,
        mapping=wire.mapping,
        entities=[
            EntityScore(
                type=e.type, score=e.score, masked=is_masked_type(e.type, choice)
            )
            for e in wire.entities
        ],
        to_confirm=[
            DetectedPii(type=e.type, surface=e.surface)
            for e in wire.entities
            if e.type not in ALWAYS_MASKED_TYPES
        ],
    )


async def redact_text(text: str, choice: PiiChoice) -> tuple[str, dict[str, str]]:
    """Redact PII in a single string and return ``(redacted_text, mapping)``.

    Same behaviour as ``redact_text_with_entities`` for callers that only need
    the text and the placeholder mapping."""
    redacted = await redact_text_with_entities(text, choice)
    return redacted.text, redacted.mapping


def _placeholder_type(placeholder: str) -> str:
    """`[LASTNAME_1]` -> `LASTNAME`."""
    return placeholder[1:].rsplit("_", 1)[0]


async def redact_messages(
    messages: list[HayhooksMessage], choices: list[PiiChoice]
) -> RedactedConversation:
    """Redact PII from user message contents, each as its own choice asks
    (``choices`` is aligned with ``messages``), leaving roles and non-user
    messages untouched. User messages are the source of inbound PII; assistant
    and system messages are server/LLM-generated. Redaction runs concurrently.

    The pii-filter service numbers placeholders *per message*, so the same
    ``[LASTNAME_1]`` could mean different people in different messages. We
    re-number into a single conversation-wide namespace so the returned mapping
    has unambiguous keys: the same surface form always gets the same placeholder,
    distinct surfaces get distinct numbers."""
    user_indices = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    to_confirm: list[list[DetectedPii]] = [[] for _ in messages]
    if not user_indices:
        return RedactedConversation(
            messages=messages, mapping={}, to_confirm=to_confirm
        )

    per_message = await asyncio.gather(
        *(
            redact_text_with_entities(messages[i].get("content", ""), choices[i])
            for i in user_indices
        )
    )

    out: list[HayhooksMessage] = [dict(m) for m in messages]  # type: ignore[misc]
    global_map: dict[str, str] = {}  # global placeholder -> surface
    surface_to_global: dict[tuple[str, str], str] = {}  # (type, surface) -> ph
    type_counts: dict[str, int] = {}

    for idx, result in zip(user_indices, per_message, strict=True):
        redacted, local_map = result.text, result.mapping
        to_confirm[idx] = result.to_confirm
        # Map this message's local placeholders onto global ones.
        local_to_global: dict[str, str] = {}
        for local_ph, surface in local_map.items():
            type_ = _placeholder_type(local_ph)
            key = (type_, surface.lower())
            global_ph = surface_to_global.get(key)
            if global_ph is None:
                type_counts[type_] = type_counts.get(type_, 0) + 1
                global_ph = f"[{type_}_{type_counts[type_]}]"
                surface_to_global[key] = global_ph
                global_map[global_ph] = surface
            local_to_global[local_ph] = global_ph

        # Rewrite the redacted text local->global in a single pass.
        out[idx]["content"] = PLACEHOLDER_RE.sub(_remap(local_to_global), redacted)

    return RedactedConversation(messages=out, mapping=global_map, to_confirm=to_confirm)


class StreamUnredactor:
    """Reverses redaction on a streamed LLM response, token by token.

    Placeholders can arrive split across stream chunks (``[LASTNAME`` then
    ``_1]``), so we hold back any trailing text that could still be the start of
    a placeholder until it either completes or is ruled out. Complete
    placeholders anywhere in the safe-to-emit text are swapped for their original
    surface via the mapping.

    The mapping is held by reference and read at ``feed`` time, so the caller may
    populate it after constructing the unredactor (redaction runs lazily, just
    before the first response chunk)."""

    def __init__(self, mapping: dict[str, str]) -> None:
        self._mapping = mapping
        self._buf = ""
        self.restored: set[str] = set()

    def feed(self, text: str) -> str:
        """Add a chunk and return the text that is now safe to emit."""
        self._buf += text
        hold = self._partial_start(self._buf)
        emit, self._buf = self._buf[:hold], self._buf[hold:]
        return self._replace(emit)

    def flush(self) -> str:
        """Emit whatever is left (called when the stream ends)."""
        out = self._replace(self._buf)
        self._buf = ""
        return out

    def _replace(self, text: str) -> str:
        if not self._mapping or "[" not in text:
            return text

        def repl(m: re.Match[str]) -> str:
            key = m.group(0)
            if key in self._mapping:
                self.restored.add(key)
                return self._mapping[key]
            return key

        return PLACEHOLDER_RE.sub(repl, text)

    @staticmethod
    def _partial_start(buf: str) -> int:
        """Index from which `buf` might be an unfinished placeholder.

        Everything before it is safe to emit. A trailing ``[`` whose following
        chars are all valid placeholder-body characters (and which has no closing
        ``]`` yet) is held back; anything else is safe."""
        i = buf.rfind("[")
        if i == -1 or "]" in buf[i:]:
            return len(buf)  # no open bracket, or it already closed
        body = buf[i + 1 :]
        if all(c.isupper() or c.isdigit() or c == "_" for c in body):
            return i  # could still grow into [TYPE_N]
        return len(buf)  # contains a char a placeholder can't -> not one
