"""Queue health rules of ``MonitoringService``.

Workers poll the job queues with ``basic_get``, so RabbitMQ always reports
0 consumers there; only the API-subscribed completed/failed queues must have
consumers.
"""

import httpx
import pytest
from sqlmodel import Session

from app.services.monitoring_service import MonitoringService


def _queue_payload(consumers: int) -> dict[str, int]:
    return {"messages_ready": 0, "messages_unacknowledged": 0, "consumers": consumers}


@pytest.fixture
def rabbitmq_api(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Serve the management API from a dict of queue name -> consumer count."""
    consumers_by_queue: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        queue_name = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=_queue_payload(consumers_by_queue[queue_name]))

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda: real_client(transport=httpx.MockTransport(handler)),
    )
    return consumers_by_queue


async def test_polled_job_queues_without_consumers_are_healthy(
    db: Session, rabbitmq_api: dict[str, int]
) -> None:
    for name in MonitoringService.QUEUE_NAMES:
        is_result_queue = "completed" in name or "failed" in name
        rabbitmq_api[name] = 8 if is_result_queue else 0

    queues = await MonitoringService(db)._get_queue_health()

    assert [q.name for q in queues if not q.is_healthy] == []


async def test_result_queue_without_consumers_is_unhealthy(
    db: Session, rabbitmq_api: dict[str, int]
) -> None:
    for name in MonitoringService.QUEUE_NAMES:
        rabbitmq_api[name] = 0 if name == "ingestion_jobs_completed" else 8

    queues = await MonitoringService(db)._get_queue_health()

    unhealthy = [(q.name, q.warning) for q in queues if not q.is_healthy]
    assert unhealthy == [("ingestion_jobs_completed", "No consumers attached")]
