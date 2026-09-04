"""Shared router for the library package.

All sub-modules attach HTTP routes to this single instance and publish
AMQP messages through ``app.core.broker.broker``.
"""

from fastapi import APIRouter

router = APIRouter(tags=["library_v2"])
