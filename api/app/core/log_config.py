"""API logging setup.

Every record from app, uvicorn and library loggers prints as
``<time> - <logger> - <level> - <message> [key=value ...]``, the same layout
as the sync worker. The trailing fields are the ones passed with ``extra=``.

Lines that repeat on a timer and carry no information are dropped:
APScheduler run bookkeeping (8 uvicorn workers each run the scheduler every
30 s), access lines for health and metrics probes, and the outbound Hayhooks
``/status`` probe the health check makes. APScheduler warnings and errors
(missed runs, job exceptions) still print.
"""

import logging

from app.core.config import settings
from app.core.metrics import EXCLUDED_PATHS

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

# Attributes every LogRecord has, plus the ones Formatter.format adds.
# Anything else on a record was passed with extra=.
_STANDARD_RECORD_ATTRS = frozenset(
    vars(logging.LogRecord("", logging.INFO, "", 0, "", None, None))
) | {"message", "asctime"}

# Extras that duplicate the message: uvicorn sets color_message for its
# coloured console formatter.
_IGNORED_EXTRAS = frozenset({"color_message"})

# URL of the Hayhooks probe sent by GET /api/v2/utils/health-check/.
_HEALTH_PROBE_URL = f"{settings.HAYSTACK_INFERENCE_URL}/status"


class ExtraFieldsFormatter(logging.Formatter):
    """Append fields passed with ``extra=`` to the message as ``[key=value ...]``."""

    def formatMessage(self, record: logging.LogRecord) -> str:
        line = super().formatMessage(record)
        fields = " ".join(
            f"{key}={value}"
            for key, value in vars(record).items()
            if key not in _STANDARD_RECORD_ATTRS and key not in _IGNORED_EXTRAS
        )
        return f"{line} [{fields}]" if fields else line


def _record_args(record: logging.LogRecord) -> tuple[object, ...]:
    """Return the positional format args of a library log record."""
    if not isinstance(record.args, tuple):
        raise TypeError(
            f"Expected tuple args on {record.name} record, got "
            f"{type(record.args).__name__}: {record.msg!r}"
        )
    return record.args


def is_not_probe_access(record: logging.LogRecord) -> bool:
    """Drop uvicorn access lines for health and metrics probes.

    uvicorn logs access as ``(client, method, path_with_query, http_version,
    status)``.
    """
    return _record_args(record)[2] not in EXCLUDED_PATHS


def is_not_health_probe_request(record: logging.LogRecord) -> bool:
    """Drop the httpx line for the health check's Hayhooks ``/status`` probe.

    httpx logs requests as ``(method, url, http_version, status, reason)``.
    """
    return str(_record_args(record)[1]) != _HEALTH_PROBE_URL


def configure_logging() -> None:
    """Route all API logging through one timestamped handler on stderr."""
    handler = logging.StreamHandler()
    handler.setFormatter(ExtraFieldsFormatter(LOG_FORMAT))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)

    # uvicorn installs its own handlers before importing the app; hand its
    # records to the root handler so they get the same format.
    for name in ("uvicorn", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True

    logging.getLogger("uvicorn.access").addFilter(is_not_probe_access)
    logging.getLogger("httpx").addFilter(is_not_health_probe_request)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
