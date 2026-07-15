"""Tests for the Redis-backed distributed QuotaStore.

Uses ``fakeredis`` (with its Lua scripting support via ``lupa``) instead of a real Redis
server, so these run in CI without external services.
"""

from __future__ import annotations

import time

import pytest

fakeredis = pytest.importorskip("fakeredis")

from mcp_harness.governance.quotas import InMemoryQuotaStore, RedisQuotaStore  # noqa: E402


@pytest.fixture
def redis_client():
    return fakeredis.FakeStrictRedis()


@pytest.fixture
def store(redis_client):
    return RedisQuotaStore(redis_client)


def test_rate_check_allows_up_to_limit_then_rejects(store):
    results = [store.rate_check("p1", per_minute=5)[0] for _ in range(7)]
    assert results == [True, True, True, True, True, False, False]


def test_rate_check_rejection_reports_retry_after(store):
    for _ in range(5):
        store.rate_check("p1", per_minute=5)
    allowed, retry_after = store.rate_check("p1", per_minute=5)
    assert allowed is False
    assert retry_after is not None
    assert retry_after > 0


def test_rate_check_refills_over_time(store, redis_client):
    for _ in range(5):
        store.rate_check("p1", per_minute=5)
    allowed, _ = store.rate_check("p1", per_minute=5)
    assert allowed is False

    # per_minute=5 refills far too slowly to observe with a real sleep in a unit test,
    # so simulate 30 elapsed seconds by backdating the bucket's stored timestamp.
    redis_client.hset(store._key("rate", "p1"), "updated", str(time.time() - 30))

    allowed, _ = store.rate_check("p1", per_minute=5)
    assert allowed is True


def test_rate_check_matches_in_memory_store_for_same_scenario():
    in_memory = InMemoryQuotaStore()
    redis_store = RedisQuotaStore(fakeredis.FakeStrictRedis())

    in_memory_results = [in_memory.rate_check("k", per_minute=3)[0] for _ in range(5)]
    redis_results = [redis_store.rate_check("k", per_minute=3)[0] for _ in range(5)]

    assert in_memory_results == redis_results == [True, True, True, False, False]


def test_acquire_and_release_slot_enforce_concurrency_limit(store):
    assert store.acquire_slot("tool-a", limit=2) is True
    assert store.acquire_slot("tool-a", limit=2) is True
    assert store.acquire_slot("tool-a", limit=2) is False

    store.release_slot("tool-a")
    assert store.acquire_slot("tool-a", limit=2) is True
    assert store.acquire_slot("tool-a", limit=2) is False


def test_release_slot_is_safe_when_nothing_held(store):
    # Should not raise or go negative.
    store.release_slot("never-acquired")
    assert store.acquire_slot("never-acquired", limit=1) is True


def test_slots_are_independent_per_key(store):
    assert store.acquire_slot("tool-a", limit=1) is True
    assert store.acquire_slot("tool-b", limit=1) is True
    assert store.acquire_slot("tool-a", limit=1) is False
    assert store.acquire_slot("tool-b", limit=1) is False
