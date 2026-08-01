"""Rate limits, aggregate caps, and concurrency limits.

All limiters are evaluated *before* the tool runs; concurrency slots are released afterwards.
The default backend is in-process. A :class:`RedisQuotaStore` extension point is provided for
distributed deployments.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..core.context import NextCall, ToolCallContext
from ..core.middleware import BaseMiddleware
from ..errors import QuotaExceeded

if TYPE_CHECKING:
    import redis


@dataclass
class _TokenBucket:
    """Classic token bucket: ``capacity`` tokens, refilling at ``refill_per_sec``."""

    capacity: float
    refill_per_sec: float
    tokens: float
    updated: float

    def _refill(self, now: float) -> None:
        elapsed = now - self.updated
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_per_sec)
            self.updated = now

    def is_idle(self, now: float, idle_ttl: float) -> bool:
        """True if this bucket can be dropped without changing any future decision.

        A bucket that has been untouched long enough to refill to capacity is
        indistinguishable from a freshly created one, so forgetting it is free.
        """
        if self.refill_per_sec <= 0:
            return False
        elapsed = now - self.updated
        return elapsed >= idle_ttl and elapsed >= self.capacity / self.refill_per_sec

    def try_consume(self, amount: float = 1.0) -> tuple[bool, float | None]:
        now = time.monotonic()
        self._refill(now)
        if self.tokens >= amount:
            self.tokens -= amount
            return True, None
        deficit = amount - self.tokens
        retry_after = deficit / self.refill_per_sec if self.refill_per_sec > 0 else None
        return False, retry_after


class QuotaStore(ABC):
    """Backend for rate buckets and concurrency slots."""

    @abstractmethod
    def rate_check(self, key: str, per_minute: int) -> tuple[bool, float | None]:
        """Consume one unit from per-minute bucket ``key``; returns ``(allowed, retry_after)``."""

    @abstractmethod
    def acquire_slot(self, key: str, limit: int) -> bool:
        """Try to take one concurrency slot for ``key`` (max ``limit``)."""

    @abstractmethod
    def release_slot(self, key: str) -> None:
        """Return a previously acquired concurrency slot."""


class InMemoryQuotaStore(QuotaStore):
    """Single-process backend. Operations are atomic on the asyncio event loop (no awaits).

    One token bucket is kept per rate-limit key. Since keys are usually principal ids, a
    long-lived server that sees many distinct callers (per-user JWT subjects, rotating service
    identities) would otherwise accumulate a bucket per caller forever, so fully-refilled idle
    buckets are swept periodically. Dropping one is not a behaviour change: a bucket that has
    been idle long enough to refill to capacity is identical to a newly created one.

    Args:
        idle_ttl: Minimum idle seconds before a refilled bucket may be swept.
        sweep_every: Sweep after this many rate checks (amortised; keeps the hot path O(1)).
    """

    def __init__(self, *, idle_ttl: float = 300.0, sweep_every: int = 1_000) -> None:
        self._buckets: dict[str, _TokenBucket] = {}
        self._slots: dict[str, int] = {}
        self.idle_ttl = idle_ttl
        self.sweep_every = max(1, sweep_every)
        self._since_sweep = 0

    def sweep(self, now: float | None = None) -> int:
        """Drop idle, fully-refilled buckets. Returns how many were removed."""
        current = time.monotonic() if now is None else now
        stale = [k for k, b in self._buckets.items() if b.is_idle(current, self.idle_ttl)]
        for key in stale:
            del self._buckets[key]
        return len(stale)

    def rate_check(self, key: str, per_minute: int) -> tuple[bool, float | None]:
        self._since_sweep += 1
        if self._since_sweep >= self.sweep_every:
            self._since_sweep = 0
            self.sweep()
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _TokenBucket(
                capacity=float(per_minute),
                refill_per_sec=per_minute / 60.0,
                tokens=float(per_minute),
                updated=time.monotonic(),
            )
            self._buckets[key] = bucket
        return bucket.try_consume(1.0)

    def acquire_slot(self, key: str, limit: int) -> bool:
        current = self._slots.get(key, 0)
        if current >= limit:
            return False
        self._slots[key] = current + 1
        return True

    def release_slot(self, key: str) -> None:
        current = self._slots.get(key, 0)
        if current <= 1:
            self._slots.pop(key, None)
        else:
            self._slots[key] = current - 1


class RedisQuotaStore(QuotaStore):
    """Distributed backend for multi-process / multi-host deployments.

    Requires ``pip install 'mcp-harness[redis]'`` and a configured ``redis.Redis`` (or
    compatible) client. Rate checks and concurrency slots are each implemented as a single
    Lua script (``EVAL``) so the read-modify-write is atomic under concurrent callers,
    matching :class:`InMemoryQuotaStore`'s semantics but shared across processes.
    """

    # KEYS[1] = bucket key. ARGV = capacity, refill_per_sec, now, amount.
    _RATE_CHECK_SCRIPT = """
        local capacity = tonumber(ARGV[1])
        local refill_per_sec = tonumber(ARGV[2])
        local now = tonumber(ARGV[3])
        local amount = tonumber(ARGV[4])

        local data = redis.call("HMGET", KEYS[1], "tokens", "updated")
        local tokens = tonumber(data[1])
        local updated = tonumber(data[2])
        if tokens == nil then
            tokens = capacity
            updated = now
        end

        local elapsed = now - updated
        if elapsed > 0 then
            tokens = math.min(capacity, tokens + elapsed * refill_per_sec)
            updated = now
        end

        local allowed = 0
        local retry_after = -1
        if tokens >= amount then
            tokens = tokens - amount
            allowed = 1
        elseif refill_per_sec > 0 then
            retry_after = (amount - tokens) / refill_per_sec
        end

        redis.call("HMSET", KEYS[1], "tokens", tostring(tokens), "updated", tostring(updated))
        redis.call("EXPIRE", KEYS[1], 3600)

        return {allowed, tostring(retry_after)}
    """

    # KEYS[1] = slot key. ARGV[1] = concurrency limit.
    _ACQUIRE_SLOT_SCRIPT = """
        local limit = tonumber(ARGV[1])
        local current = tonumber(redis.call("GET", KEYS[1])) or 0
        if current >= limit then
            return 0
        end
        redis.call("INCR", KEYS[1])
        redis.call("EXPIRE", KEYS[1], 3600)
        return 1
    """

    # KEYS[1] = slot key.
    _RELEASE_SLOT_SCRIPT = """
        local current = tonumber(redis.call("GET", KEYS[1]))
        if current == nil or current <= 1 then
            redis.call("DEL", KEYS[1])
        else
            redis.call("DECR", KEYS[1])
        end
        return 1
    """

    def __init__(self, client: redis.Redis, *, namespace: str = "mcp-harness:quota") -> None:
        self.client = client
        self.namespace = namespace

    def _key(self, *parts: str) -> str:
        return ":".join((self.namespace, *parts))

    def rate_check(self, key: str, per_minute: int) -> tuple[bool, float | None]:
        refill_per_sec = per_minute / 60.0
        result = self.client.eval(
            self._RATE_CHECK_SCRIPT,
            1,
            self._key("rate", key),
            per_minute,
            refill_per_sec,
            time.time(),
            1.0,
        )
        allowed, retry_raw = result
        if int(allowed):
            return True, None
        retry_after = float(retry_raw)
        return False, retry_after if retry_after >= 0 else None

    def acquire_slot(self, key: str, limit: int) -> bool:
        result = self.client.eval(self._ACQUIRE_SLOT_SCRIPT, 1, self._key("slot", key), limit)
        return bool(int(result))

    def release_slot(self, key: str) -> None:
        self.client.eval(self._RELEASE_SLOT_SCRIPT, 1, self._key("slot", key))


class Quotas(BaseMiddleware):
    """Enforce per-principal rate limits, per-team caps, and per-tool concurrency limits.

    Args:
        per_principal_per_minute: Max calls per principal per minute (token bucket).
        per_team_per_minute: Max calls per team per minute (aggregate cap).
        concurrency: ``{tool_name: max_concurrent}`` limit, applied per principal.
        default_concurrency: Concurrency limit for tools not in ``concurrency``.
        store: Backend; defaults to :class:`InMemoryQuotaStore`.
    """

    name = "quotas"

    def __init__(
        self,
        *,
        per_principal_per_minute: int | None = None,
        per_team_per_minute: int | None = None,
        concurrency: Mapping[str, int] | None = None,
        default_concurrency: int | None = None,
        store: QuotaStore | None = None,
    ) -> None:
        super().__init__()
        self.per_principal_per_minute = per_principal_per_minute
        self.per_team_per_minute = per_team_per_minute
        self.concurrency = dict(concurrency or {})
        self.default_concurrency = default_concurrency
        self.store = store or InMemoryQuotaStore()

    def _concurrency_limit(self, tool: str) -> int | None:
        return self.concurrency.get(tool, self.default_concurrency)

    async def __call__(self, ctx: ToolCallContext, call_next: NextCall) -> Any:
        principal = ctx.principal

        if self.per_principal_per_minute is not None:
            allowed, retry = self.store.rate_check(
                f"principal:{principal.id}", self.per_principal_per_minute
            )
            if not allowed:
                raise QuotaExceeded(
                    "principal",
                    f"{principal.id} exceeded {self.per_principal_per_minute}/min",
                    retry,
                )

        if self.per_team_per_minute is not None and principal.team:
            allowed, retry = self.store.rate_check(
                f"team:{principal.team}", self.per_team_per_minute
            )
            if not allowed:
                raise QuotaExceeded(
                    "team",
                    f"team '{principal.team}' exceeded {self.per_team_per_minute}/min",
                    retry,
                )

        limit = self._concurrency_limit(ctx.tool)
        if limit is None:
            return await call_next(ctx)

        slot_key = f"{principal.id}:{ctx.tool}"
        if not self.store.acquire_slot(slot_key, limit):
            raise QuotaExceeded(
                "concurrency",
                f"{principal.id} already at {limit} concurrent call(s) to '{ctx.tool}'",
            )
        try:
            return await call_next(ctx)
        finally:
            self.store.release_slot(slot_key)


__all__ = [
    "Quotas",
    "QuotaStore",
    "InMemoryQuotaStore",
    "RedisQuotaStore",
]
