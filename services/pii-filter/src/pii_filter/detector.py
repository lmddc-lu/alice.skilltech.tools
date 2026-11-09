import logging
from typing import Protocol, TypedDict

logger = logging.getLogger(__name__)


class Entity(TypedDict):
    type: str
    start: int
    end: int
    score: float
    surface: str


class DetectorProtocol(Protocol):
    model_name: str
    device: str

    def detect(self, text: str, min_score: float) -> list[Entity]: ...


class PiiDetector:
    """Thin wrapper around a Presidio ``AnalyzerEngine``.

    Loading the GLiNER model is expensive, so callers should construct one
    instance and reuse it. The engine uses Presidio's no-op NLP engine: every
    recognizer is self-contained (see ``pii_filter.recognizers``), so no spaCy
    model is needed. GLiNER chunks long inputs itself.
    """

    def __init__(self, model_name: str, device: str) -> None:
        # Imported lazily so unit tests can run without loading presidio/torch
        # and so the import cost is only paid by the service process.
        from presidio_analyzer import AnalyzerEngine
        from presidio_analyzer.nlp_engine import NoOpNlpEngine

        from pii_filter.recognizers import (
            LANGUAGE,
            PRONOUNS_ALLOW_LIST_REGEX,
            build_registry,
        )

        logger.info(
            "Loading PII model", extra={"model_name": model_name, "device": device}
        )
        nlp_engine = NoOpNlpEngine(
            models=[{"lang_code": LANGUAGE, "model_name": "no_op"}]
        )
        nlp_engine.load()
        self._engine = AnalyzerEngine(
            nlp_engine=nlp_engine,
            registry=build_registry(model_name=model_name, device=device),
            supported_languages=[LANGUAGE],
        )
        self._language = LANGUAGE
        self._allow_list = [PRONOUNS_ALLOW_LIST_REGEX]
        self.model_name = model_name
        self.device = device
        logger.info(
            "PII model loaded",
            extra={"entity_types": sorted(self._engine.get_supported_entities())},
        )

    def detect(self, text: str, min_score: float) -> list[Entity]:
        if not text or not text.strip():
            return []
        results = self._engine.analyze(
            text=text,
            language=self._language,
            score_threshold=min_score,
            allow_list=self._allow_list,
            allow_list_match="regex",
        )
        entities = [
            Entity(
                type=r.entity_type,
                start=r.start,
                end=r.end,
                score=float(r.score),
                surface=text[r.start : r.end],
            )
            for r in results
        ]
        return sorted(entities, key=lambda e: e["start"])
