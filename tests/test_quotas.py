"""Rate limits, team caps, and concurrency limits."""

from __future__ import annotations

import asyncio
import time

import pytest

from mcp_harness import Harness, QuotaExceeded
from mcp_harness.governance import Quotas
from mcp_harness.governance.quotas import InMemoryQuotaStore, _TokenBucket
from mcp_harness.testing import HarnessTestClient, MockPrincipal


async def test_per_principal_rate_limit_trips():
    h = Harness(name="t", middleware=[Quotas(per_principal_per_minute=2)])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a"))
    assert await client.call("ping") == "pong"
    assert await client.call("ping") == "pong"
    with pytest.raises(QuotaExceeded) as exc:
        await client.call("ping")
    assert exc.value.scope == "principal"
    assert exc.value.retry_after is not None


async def test_team_cap_shared_across_principals():
    h = Harness(name="t", middleware=[Quotas(per_team_per_minute=1)])

    @h.tool()
    async def ping() -> str:
        return "pong"

    a = HarnessTestClient(h, principal=MockPrincipal("svc-a", team="finance"))
    b = HarnessTestClient(h, principal=MockPrincipal("svc-b", team="finance"))
    assert await a.call("ping") == "pong"
    with pytest.raises(QuotaExceeded) as exc:
        await b.call("ping")
    assert exc.value.scope == "team"


async def test_concurrency_limit_rejects_second_caller():
    release = asyncio.Event()
    started = asyncio.Event()
    h = Harness(name="t", middleware=[Quotas(concurrency={"slow": 1})])

    @h.tool()
    async def slow() -> str:
        started.set()
        await release.wait()
        return "done"

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a"))
    first = asyncio.create_task(client.call("slow"))
    await started.wait()  # first call is in-flight, holding the only slot

    with pytest.raises(QuotaExceeded) as exc:
        await client.call("slow")
    assert exc.value.scope == "concurrency"

    release.set()
    assert await first == "done"
    # Slot released -> a subsequent call succeeds (release event is already set).
    assert await client.call("slow") == "done"


def test_release_slot_decrements_without_clearing_when_others_held():
    store = InMemoryQuotaStore()
    assert store.acquire_slot("k", limit=2)
    assert store.acquire_slot("k", limit=2)
    store.release_slot("k")
    # One slot still held -> the next acquire must respect the remaining count.
    assert store.acquire_slot("k", limit=2)
    assert not store.acquire_slot("k", limit=2)



async def test_no_limits_passes_through():
    h = Harness(name="t", middleware=[Quotas()])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal())
    for _ in range(100):
        assert await client.call("ping") == "pong"


def test_in_memory_store_sweeps_idle_refilled_buckets():
    store = InMemoryQuotaStore(idle_ttl=60.0)
    now = time.monotonic()

    for i in range(50):
        store.rate_check(f"principal:user-{i}", 60)
    assert len(store._buckets) == 50

    # Nothing is idle yet, so nothing is dropped.
    assert store.sweep(now) == 0
    assert len(store._buckets) == 50

    # Well past both the idle TTL and the time needed to refill to capacity.
    assert store.sweep(now + 3600) == 50
    assert store._buckets == {}


def test_sweeping_a_bucket_does_not_change_the_decision_it_would_have_made():
    store = InMemoryQuotaStore(idle_ttl=0.0)
    for _ in range(60):
        assert store.rate_check("principal:a", 60)[0] is True
    assert store.rate_check("principal:a", 60)[0] is False  # bucket now empty

    # A bucket is only swept once it would have refilled anyway, so the caller sees the
    # same "allowed" answer whether or not the sweep happened.
    assert store.sweep(time.monotonic() + 3600) == 1
    assert store.rate_check("principal:a", 60)[0] is True


def test_partially_refilled_bucket_survives_a_sweep():
    store = InMemoryQuotaStore(idle_ttl=0.0)
    store.rate_check("principal:a", 60)  # 60/min -> a full refill takes 60s
    bucket = store._buckets["principal:a"]

    # 10s idle: past idle_ttl, but not long enough to be back at capacity.
    assert bucket.is_idle(bucket.updated + 10, 0.0) is False
    assert store.sweep(bucket.updated + 10) == 0
    assert "principal:a" in store._buckets


async def test_rate_checks_trigger_periodic_sweeps():
    store = InMemoryQuotaStore(idle_ttl=0.0, sweep_every=10)
    store._buckets["stale"] = _TokenBucket(
        capacity=60.0, refill_per_sec=1.0, tokens=0.0, updated=time.monotonic() - 3600
    )

    for _ in range(9):
        store.rate_check("principal:live", 600)
    assert "stale" in store._buckets  # not yet at the sweep interval

    store.rate_check("principal:live", 600)
    assert "stale" not in store._buckets
    assert "principal:live" in store._buckets  # the active bucket is untouched
