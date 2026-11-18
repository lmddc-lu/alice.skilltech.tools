"""Non-RAG generation endpoint: summarise one supervised-room transcript.

Served by Hayhooks as ``POST /summarize/run``. Called by the API's summary
sweep once a room closes; the answer replaces the room transcript, so the
prompt keeps redaction placeholders opaque and reports flags only from the
counts the API passes in.
"""

import time
from typing import Any

from config import (
    GENERATION_MODEL_ID,
    LLM_API_BASE,
    LLM_API_KEY,
    LLM_TOP_P,
    SUMMARIZE_LANGUAGES,
    SUMMARIZE_MAX_RETRIES,
    SUMMARIZE_MAX_TOKENS,
    SUMMARIZE_TEMPLATE,
    SUMMARIZE_TIMEOUT,
    SUMMARIZE_TRANSCRIPT_MAX_CHARS,
    SUMMARIZE_TRUNCATION_NOTE,
)
from fastapi import HTTPException
from hayhooks import BasePipelineWrapper
from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.dataclasses import ChatMessage
from haystack.utils import Secret
from loguru import logger

from .summarizer import (
    InvalidSummaryReplyError,
    RoomSummary,
    UnknownSummaryLanguageError,
    parse_summary,
    render_summary_prompt,
    reply_text,
    summary_language,
    truncate_transcript,
)


class SummarizePipelineWrapper(BasePipelineWrapper):
    """One bounded LLM call per room summary."""

    def setup(self) -> None:
        # Same generator setup as the query rewriter: reasoning off through the
        # top-level reasoning_effort field (the only knob the served model
        # honours), explicit timeout, retry and token caps instead of the
        # client defaults. A little temperature keeps the prose readable. The
        # RoomSummary response format makes the served model answer with that
        # JSON shape (constrained decoding), so no Markdown has to be parsed.
        self.generator = OpenAIChatGenerator(
            api_key=Secret.from_token(LLM_API_KEY),
            model=GENERATION_MODEL_ID,
            api_base_url=LLM_API_BASE,
            timeout=SUMMARIZE_TIMEOUT,
            max_retries=SUMMARIZE_MAX_RETRIES,
            generation_kwargs={
                "temperature": 0.2,
                "top_p": LLM_TOP_P,
                "max_tokens": SUMMARIZE_MAX_TOKENS,
                "extra_body": {"reasoning_effort": "none"},
                "response_format": RoomSummary,
            },
        )
        logger.info("Summarize pipeline initialized")

    def _prompt(
        self, transcript: str, language: str, room_label: str, flag_summary: str
    ) -> tuple[str, bool]:
        try:
            language_name = summary_language(language, SUMMARIZE_LANGUAGES)
        except UnknownSummaryLanguageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        text, truncated = truncate_transcript(
            transcript, SUMMARIZE_TRANSCRIPT_MAX_CHARS
        )
        prompt = render_summary_prompt(
            SUMMARIZE_TEMPLATE,
            SUMMARIZE_TRUNCATION_NOTE,
            text,
            language_name,
            room_label,
            flag_summary,
            truncated,
        )
        return prompt, truncated

    @staticmethod
    def _result(
        result: dict[str, Any], truncated: bool, elapsed: float
    ) -> dict[str, Any]:
        text = reply_text(result)
        if not text:
            logger.warning(f"Room summary came back empty after {elapsed:.1f}s")
            return {"success": False, "summary": None, "truncated": truncated}
        try:
            summary = parse_summary(text)
        except InvalidSummaryReplyError as exc:
            logger.error(f"Room summary reply rejected after {elapsed:.1f}s: {exc}")
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        logger.info(f"Room summary generated in {elapsed:.1f}s ({len(text)} chars)")
        return {
            "success": True,
            "summary": summary.model_dump(),
            "truncated": truncated,
        }

    def run_api(
        self, transcript: str, language: str, room_label: str, flag_summary: str
    ) -> dict[str, Any]:
        """Summarise a transcript.

        :param transcript: the redacted conversation, one line per message.
        :param language: session language code (fr, de, en, lb).
        :param room_label: how the teacher names this room.
        :param flag_summary: sentence describing the room's flags, written by the API.
        """
        prompt, truncated = self._prompt(transcript, language, room_label, flag_summary)
        start = time.monotonic()
        try:
            result = self.generator.run(messages=[ChatMessage.from_user(prompt)])
        except Exception as exc:
            logger.error(f"Room summary generation failed: {type(exc).__name__}: {exc}")
            raise HTTPException(
                status_code=502,
                detail=f"summary generation failed: {type(exc).__name__}: {exc}",
            ) from exc
        return self._result(result, truncated, time.monotonic() - start)

    async def run_api_async(
        self, transcript: str, language: str, room_label: str, flag_summary: str
    ) -> dict[str, Any]:
        prompt, truncated = self._prompt(transcript, language, room_label, flag_summary)
        start = time.monotonic()
        try:
            result = await self.generator.run_async(
                messages=[ChatMessage.from_user(prompt)]
            )
        except Exception as exc:
            logger.error(f"Room summary generation failed: {type(exc).__name__}: {exc}")
            raise HTTPException(
                status_code=502,
                detail=f"summary generation failed: {type(exc).__name__}: {exc}",
            ) from exc
        return self._result(result, truncated, time.monotonic() - start)


PipelineWrapper = SummarizePipelineWrapper
