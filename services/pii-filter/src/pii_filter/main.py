import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from pii_filter.detector import DetectorProtocol, PiiDetector
from pii_filter.redaction import drop_overlaps, redact_with_placeholders
from pii_filter.schemas import (
    Entity,
    HealthResponse,
    RedactRequest,
    RedactResponse,
)

logger = logging.getLogger(__name__)

MODEL_NAME = os.environ["PII_MODEL_NAME"]
# Torch device for the GLiNER model: "cpu", "cuda", "cuda:1"...
DEVICE = os.getenv("PII_DEVICE", "cpu")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.detector = PiiDetector(model_name=MODEL_NAME, device=DEVICE)
    yield


app = FastAPI(title="PII Filter", version="0.1.0", lifespan=lifespan)


def _detector(app: FastAPI) -> DetectorProtocol:
    detector: DetectorProtocol | None = getattr(app.state, "detector", None)
    if detector is None:
        raise HTTPException(status_code=503, detail="Model not loaded")
    return detector


@app.get("/healthz", response_model=HealthResponse, tags=["health"])
def healthz() -> HealthResponse:
    return HealthResponse(status="ok", model_loaded=True)


@app.get("/readyz", response_model=HealthResponse, tags=["health"])
def readyz() -> HealthResponse:
    detector: DetectorProtocol | None = getattr(app.state, "detector", None)
    if detector is None:
        raise HTTPException(status_code=503, detail="Model not loaded")
    return HealthResponse(
        status="ready",
        model_loaded=True,
        model_name=detector.model_name,
        device=detector.device,
    )


@app.post("/redact", response_model=RedactResponse, tags=["pii"])
def redact(req: RedactRequest) -> RedactResponse:
    detector = _detector(app)
    detected = drop_overlaps(detector.detect(req.text, min_score=req.min_score))
    to_redact = (
        detected
        if req.redact_types is None
        else [e for e in detected if e["type"] in req.redact_types]
    )
    redacted_text, mapping = redact_with_placeholders(req.text, to_redact)
    return RedactResponse(
        redacted_text=redacted_text,
        entities=[Entity(**e) for e in detected],
        mapping=mapping,
    )
