"""Shared router for the admin package.

Sub-modules attach HTTP routes to this single instance and publish AMQP
messages (reindex jobs) through ``app.core.broker.broker``. Every route
requires the admin role.
"""

from fastapi import APIRouter

router = APIRouter(tags=["admin"])
