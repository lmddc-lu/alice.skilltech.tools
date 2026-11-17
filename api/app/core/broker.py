"""The API's single RabbitMQ broker.

HTTP routes publish through it and ``app.api_v2.routes.workers`` attaches
its subscribers to it. ``app.main`` wraps the FastAPI app with
``FastStreamAPI``, which connects it at startup and closes it at shutdown.
"""

from faststream.rabbit import RabbitBroker

from app.core.config import settings

broker = RabbitBroker(settings.RABBITMQ_URL)
