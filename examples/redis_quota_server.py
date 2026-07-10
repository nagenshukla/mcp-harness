"""A governed MCP server using the Redis-backed distributed quota store.

The default :class:`~mcp_harness.governance.quotas.InMemoryQuotaStore` only tracks rate
limits and concurrency slots within a single process. Once you run more than one worker
(multiple processes, a multi-host deployment, or several containers behind a load
balancer), each process would enforce its own separate limit -- a user could get
``per_principal_per_minute`` calls through *each* worker. :class:`RedisQuotaStore` shares
the token buckets and concurrency slots across all of them via Redis, so the limit is
enforced globally.

Reach for it when: you're running more than one server process/replica and need quotas
to hold across all of them. Stick with the in-memory default for a single-process
deployment -- it's simpler and has no external dependency.

Requires ``pip install 'mcp-harness[redis]'`` for a real deployment (a ``redis.Redis``
client). This example's ``--demo`` mode uses ``fakeredis`` instead, so it runs with no
real Redis server -- install it with ``pip install fakeredis`` (already included in the
``dev`` extra) just to try this file out.

Two ways to run it:

* ``python examples/redis_quota_server.py`` -- serve over stdio against a real Redis
  instance at ``redis://localhost:6379`` (requires ``pip install 'mcp-harness[server,redis]'``
  and a running Redis).
* ``python examples/redis_quota_server.py --demo`` -- drive it in-process with
  ``fakeredis`` and the bundled test client, showing the quota holding across two
  simulated "workers" that share the same store.
"""

from __future__ import annotations

import asyncio
import sys

from mcp_harness import Harness, QuotaExceeded
from mcp_harness.governance import Quotas
from mcp_harness.governance.quotas import RedisQuotaStore
from mcp_harness.testing import HarnessTestClient, MockPrincipal


def _build_harness(store: RedisQuotaStore) -> Harness:
    harness = Harness(
        name="redis-quota-mcp",
        middleware=[
            Quotas(per_principal_per_minute=5, store=store),
        ],
    )

    @harness.tool()
    async def ping() -> str:
        return "pong"

    return harness


async def _demo() -> None:
    """Show two "worker" processes sharing one Redis-backed quota."""
    import fakeredis

    shared_client = fakeredis.FakeStrictRedis()
    store = RedisQuotaStore(shared_client)

    # Two Harness instances simulate two separate server processes; they share `store`
    # the way two real processes would share one Redis instance.
    worker_a = _build_harness(store)
    worker_b = _build_harness(store)

    principal = MockPrincipal("svc-demo", team="platform")
    client_a = HarnessTestClient(worker_a, principal=principal)
    client_b = HarnessTestClient(worker_b, principal=principal)

    print("Limit is 5 calls/min for this principal, shared across both workers.")
    allowed = 0
    for i in range(8):
        client = client_a if i % 2 == 0 else client_b
        worker_name = "A" if i % 2 == 0 else "B"
        try:
            await client.call("ping", {})
            allowed += 1
            print(f"  call {i + 1} via worker {worker_name}: allowed")
        except QuotaExceeded as exc:
            print(f"  call {i + 1} via worker {worker_name}: rejected ({exc})")

    print(f"\n{allowed} of 8 calls allowed -- the limit held across both workers.")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        asyncio.run(_demo())
    else:
        import redis

        harness = _build_harness(RedisQuotaStore(redis.Redis(host="localhost", port=6379)))
        harness.run()
