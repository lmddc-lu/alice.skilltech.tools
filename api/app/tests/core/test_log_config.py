import logging

import httpx

from app.core.config import settings
from app.core.log_config import (
    LOG_FORMAT,
    ExtraFieldsFormatter,
    is_not_health_probe_request,
    is_not_probe_access,
)


def _record(
    name: str, msg: str, args: tuple[object, ...], extra: dict[str, str]
) -> logging.LogRecord:
    return logging.getLogger(name).makeRecord(
        name, logging.INFO, __file__, 1, msg, args, None, extra=extra
    )


def test_formatter_appends_extra_fields() -> None:
    record = _record(
        "app.test", "Queued web page fetch", (), {"url_id": "u1", "chatbot_id": "c1"}
    )

    line = ExtraFieldsFormatter(LOG_FORMAT).format(record)

    assert line.endswith(
        " - app.test - INFO - Queued web page fetch [url_id=u1 chatbot_id=c1]"
    )


def test_formatter_without_extras_prints_message_only() -> None:
    record = _record("app.test", "Started %s", ("worker",), {})

    line = ExtraFieldsFormatter(LOG_FORMAT).format(record)

    assert line.endswith(" - app.test - INFO - Started worker")


def test_access_filter_drops_probe_paths_only() -> None:
    def access(path: str) -> logging.LogRecord:
        return _record(
            "uvicorn.access",
            '%s - "%s %s HTTP/%s" %d',
            ("10.0.0.1:0", "GET", path, "1.1", 200),
            {},
        )

    assert not is_not_probe_access(access("/metrics"))
    assert not is_not_probe_access(access("/api/v2/utils/health-check/"))
    assert is_not_probe_access(access("/api/v2/chatbots"))


def test_httpx_filter_drops_health_probe_only() -> None:
    def request(url: str) -> logging.LogRecord:
        return _record(
            "httpx",
            'HTTP Request: %s %s "%s %d %s"',
            ("GET", httpx.URL(url), "HTTP/1.1", 200, "OK"),
            {},
        )

    base = settings.HAYSTACK_INFERENCE_URL
    assert not is_not_health_probe_request(request(f"{base}/status"))
    assert is_not_health_probe_request(request(f"{base}/session_manager/run"))
