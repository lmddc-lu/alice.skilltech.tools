"""Postgres advisory locks keyed on a UUID, for request-time critical sections."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session

# pg_try_advisory_lock takes a bigint: fold the UUID into the int63 range.
# A collision only serializes two unrelated sections.
_INT63_MASK = (1 << 63) - 1
# how long a caller waits for the holder; holders only create and publish
# a job, which takes well under a second
LOCK_TIMEOUT_SECONDS = 30.0
_LOCK_POLL_SECONDS = 0.2


class AdvisoryLockTimeoutError(RuntimeError):
    """Another request held the lock past LOCK_TIMEOUT_SECONDS."""


@asynccontextmanager
async def uuid_advisory_lock(
    session: Session, key: UUID, purpose: str
) -> AsyncIterator[None]:
    """Hold a Postgres advisory lock serializing every section keyed on key.

    ``purpose`` names the section in the timeout error ("reindex of
    knowledge base <id>"). The lock is polled with pg_try_advisory_lock
    instead of waiting in pg_advisory_lock: a blocking wait would stall the
    event loop, and deadlock when the holder awaits on the same API process.
    It lives on its own connection, so the session's commits inside the
    critical section do not release it. SQLite (tests) is single-process and
    takes no lock.
    """
    bind = session.get_bind().engine
    if bind.dialect.name != "postgresql":
        yield
        return

    lock_key = key.int & _INT63_MASK
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    with bind.connect() as conn:
        while not conn.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": lock_key}
        ).scalar():
            if time.monotonic() >= deadline:
                raise AdvisoryLockTimeoutError(
                    f"Another {purpose} held its lock for over {LOCK_TIMEOUT_SECONDS}s"
                )
            await asyncio.sleep(_LOCK_POLL_SECONDS)
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": lock_key})
