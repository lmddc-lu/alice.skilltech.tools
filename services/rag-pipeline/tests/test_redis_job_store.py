"""Unit tests for RedisJobStore.get_result (with a mocked Redis client)."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def store_and_client():
    # patch redis.from_url so __init__ doesn't connect
    redis_mod = sys.modules["redis"]
    mock_client = MagicMock()
    mock_client.ping.return_value = True
    redis_mod.from_url = MagicMock(return_value=mock_client)

    from RedisJobStore import RedisJobStore

    return RedisJobStore(), mock_client


def test_returns_the_stored_result(store_and_client):
    store, client = store_and_client
    client.hgetall.return_value = {"status": "completed", "result": '{"success": true}'}

    assert store.get_result("job-1") == {"success": True}


def test_missing_job_or_result_is_none(store_and_client):
    store, client = store_and_client
    client.hgetall.return_value = {}
    assert store.get_result("job-1") is None

    client.hgetall.return_value = {"status": "running", "result": ""}
    assert store.get_result("job-1") is None


def test_corrupt_result_raises_with_the_job_id(store_and_client):
    from RedisJobStore import CorruptJobResultError

    store, client = store_and_client
    client.hgetall.return_value = {"status": "completed", "result": '{"success": tr'}

    with pytest.raises(CorruptJobResultError, match="job-1"):
        store.get_result("job-1")
