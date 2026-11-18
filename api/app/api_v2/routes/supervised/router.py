"""Shared router for the supervised-sessions package.

A plain APIRouter: these endpoints publish on the valkey event bus, not on
RabbitMQ, so they do not need the FastStream router the chatbots package
uses. Sub-modules attach their routes to this instance.
"""

from fastapi import APIRouter

router = APIRouter(tags=["supervised_v2"])
