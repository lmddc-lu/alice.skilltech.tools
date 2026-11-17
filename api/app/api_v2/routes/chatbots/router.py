"""Shared router for the chatbots package.

All sub-modules attach HTTP routes to this single instance and publish
AMQP messages through ``app.core.broker.broker``.
"""

from fastapi import APIRouter

router = APIRouter(tags=["chatbots_v2"])
