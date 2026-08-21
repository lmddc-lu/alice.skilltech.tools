"""Rate limiting configuration using slowapi.

Counters live in the storage backend configured by RATELIMIT_STORAGE_URI
(the shared valkey service in docker), so limits hold across all uvicorn
workers. Keys are the client address, which uvicorn resolves from
X-Forwarded-For for peers listed in FORWARDED_ALLOW_IPS (the frontend nginx).
"""

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings

limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=settings.RATELIMIT_STORAGE_URI,
)
