"""Error reporting for SSE streaming generators."""

import json
import logging
from collections.abc import AsyncIterator

from fastapi import HTTPException

logger = logging.getLogger(__name__)

# Response headers for SSE endpoints. X-Accel-Buffering disables response
# buffering in every nginx-family proxy on the path (our frontend nginx and
# any reverse proxy in front of it), so tokens reach the client as they are
# produced instead of sitting in a proxy buffer.
SSE_HEADERS = {
    "X-Accel-Buffering": "no",
    "Cache-Control": "no-cache",
}


GENERIC_STREAM_ERROR = "The response stream failed before completing."


def _error_event(message: str) -> bytes:
    payload = {"error": {"message": message, "type": "stream_error"}}
    return ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")


async def stream_with_error_reporting(
    stream: AsyncIterator[bytes], request_label: str
) -> AsyncIterator[bytes]:
    """Yield from ``stream``; on failure log the traceback and emit an SSE error event.

    ``request_label`` identifies the request in logs (endpoint plus resource id).
    """
    try:
        async for chunk in stream:
            yield chunk
    except HTTPException as e:
        logger.exception("Streaming failed for %s: %s", request_label, e.detail)
        yield _error_event(GENERIC_STREAM_ERROR)
    except Exception:
        logger.exception("Streaming failed for %s", request_label)
        yield _error_event(GENERIC_STREAM_ERROR)
