"""Async audit logging: shape-only records, flush, and value capture."""

from __future__ import annotations

import warnings

import pytest

from mcp_harness import Harness
from mcp_harness.core.middleware import BaseMiddleware
from mcp_harness.governance import AuditLog
from mcp_harness.governance.sinks import NullSink, Sink
from mcp_harness.testing import HarnessTestClient, MockPrincipal


class FailingSink(Sink):
    """A sink whose emit() always raises, to exercise the worker's failure handling."""

    async def emit(self, record) -> None:
        raise RuntimeError("sink down")


async def test_audit_records_shape_only_by_default(list_sink):
    sink = list_sink
    audit = AuditLog(sink=sink)
    h = Harness(name="t", middleware=[audit])

    @h.tool()
    async def search(customer_id: str, limit: int = 5) -> dict:
        return {"hits": []}

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a", team="finance"))
    await client.call("search", {"customer_id": "c1", "limit": 3})
    await audit.flush()

    assert len(sink.records) == 1
    rec = sink.records[0]
    assert rec["tool"] == "search"
    assert rec["principal_id"] == "svc-a"
    assert rec["team"] == "finance"
    assert rec["status"] == "ok"
    assert sorted(rec["arg_names"]) == ["customer_id", "limit"]
    assert rec["arg_types"] == {"customer_id": "str", "limit": "int"}
    # Values are NOT captured by default.
    assert "arguments" not in rec


async def test_audit_can_include_argument_values(list_sink):
    sink = list_sink
    audit = AuditLog(sink=sink, include_arguments=True)
    h = Harness(name="t", middleware=[audit])

    @h.tool()
    async def search(customer_id: str) -> dict:
        return {}

    client = HarnessTestClient(h, principal=MockPrincipal())
    await client.call("search", {"customer_id": "c1"})
    await audit.flush()
    assert sink.records[0]["arguments"] == {"customer_id": "c1"}


async def test_audit_records_errors(list_sink):
    sink = list_sink
    audit = AuditLog(sink=sink)
    h = Harness(name="t", middleware=[audit])

    @h.tool()
    async def boom() -> None:
        raise ValueError("nope")

    client = HarnessTestClient(h, principal=MockPrincipal())
    try:
        await client.call("boom")
    except ValueError:
        pass
    await audit.flush()
    rec = sink.records[0]
    assert rec["status"] == "error"
    assert "nope" in rec["error"]


async def test_audit_drops_record_when_queue_full(list_sink):
    sink = list_sink
    audit = AuditLog(sink=sink, max_queue=1)
    h = Harness(name="t", middleware=[audit])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal())
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # Neither call yields to the event loop, so the drain worker never
        # gets a chance to run between them: the queue fills on the first
        # call and the second must be dropped rather than block the tool.
        await client.call("ping")
        await client.call("ping")

    assert any("audit queue full" in str(w.message) for w in caught)
    await audit.flush()
    assert len(sink.records) == 1


async def test_audit_worker_survives_sink_failure():
    audit = AuditLog(sink=FailingSink())
    h = Harness(name="t", middleware=[audit])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal())
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await client.call("ping")
        await audit.flush()

    assert any("audit sink failed" in str(w.message) for w in caught)
    # The worker keeps running after a sink failure rather than dying.
    assert audit._worker is not None and not audit._worker.done()


async def test_audit_aclose_drains_and_stops_worker(list_sink):
    sink = list_sink
    audit = AuditLog(sink=sink)
    h = Harness(name="t", middleware=[audit])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal())
    await client.call("ping")
    await audit.aclose()

    assert len(sink.records) == 1
    assert audit._worker is None


async def test_harness_aclose_drains_audit_and_closes_sinks():
    class ClosingSink(Sink):
        def __init__(self) -> None:
            self.records: list[dict] = []
            self.closed = False

        async def emit(self, record) -> None:
            self.records.append(record.to_dict())

        async def aclose(self) -> None:
            self.closed = True

    sink = ClosingSink()
    audit = AuditLog(sink=sink)
    h = Harness(name="t", middleware=[audit])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a"))
    await client.call("ping", {})

    # aclose() drains the background queue without the caller knowing about AuditLog.
    await h.aclose()
    assert [r["tool"] for r in sink.records] == ["ping"]
    assert sink.closed is True


async def test_harness_async_context_manager_closes_pipeline():
    audit = AuditLog(sink=NullSink())
    async with Harness(name="t", middleware=[audit]) as h:

        @h.tool()
        async def ping() -> str:
            return "pong"

        await HarnessTestClient(h, principal=MockPrincipal("svc-a")).call("ping", {})

    assert audit._worker is None


async def test_harness_aclose_warns_and_continues_past_a_failing_layer():
    class BadMiddleware(BaseMiddleware):
        name = "bad"

        async def aclose(self) -> None:
            raise RuntimeError("close failed")

    audit = AuditLog(sink=NullSink())
    h = Harness(name="t", middleware=[BadMiddleware(), audit])

    @h.tool()
    async def ping() -> str:
        return "pong"

    await HarnessTestClient(h, principal=MockPrincipal("svc-a")).call("ping", {})
    assert audit._worker is not None  # the background worker is running

    with pytest.warns(RuntimeWarning, match="error closing middleware 'bad'"):
        await h.aclose()

    # The layer after the failing one still got closed.
    assert audit._worker is None
