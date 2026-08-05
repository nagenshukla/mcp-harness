"""Structured logging and metrics."""

from __future__ import annotations

import contextlib
import json
import logging
import sys

import pytest

from mcp_harness import Harness
from mcp_harness.observability import JSONFormatter, Metrics, StructuredLogging, get_json_logger
from mcp_harness.observability.metrics import _InMemoryBackend
from mcp_harness.testing import HarnessTestClient, MockPrincipal


class _CaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


async def test_structured_logging_emits_correlated_fields():
    logger = logging.getLogger("test.harness")
    logger.handlers.clear()
    handler = _CaptureHandler()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

    h = Harness(name="t", middleware=[StructuredLogging(logger=logger)])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a", team="finance"))
    await client.call("ping")

    finish = [r for r in handler.records if r.getMessage() == "tool_call.finish"]
    assert finish, "expected a finish log line"
    rec = finish[0]
    assert rec.trace_id  # correlation id present
    assert rec.tool == "ping"
    assert rec.principal_id == "svc-a"
    assert rec.team == "finance"
    assert rec.status == "ok"


async def test_structured_logging_logs_error_fields_on_failure():
    logger = logging.getLogger("test.harness.errors")
    logger.handlers.clear()
    handler = _CaptureHandler()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

    h = Harness(name="t", middleware=[StructuredLogging(logger=logger)])

    @h.tool()
    async def boom() -> None:
        raise ValueError("kaboom")

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a", team="finance"))
    with contextlib.suppress(ValueError):
        await client.call("boom")

    finish = [r for r in handler.records if r.getMessage() == "tool_call.finish"]
    assert finish, "expected a finish log line"
    rec = finish[0]
    assert rec.levelname == "ERROR"
    assert rec.error == "kaboom"
    assert rec.error_type == "ValueError"


async def test_metrics_snapshot_counts_calls():
    metrics = Metrics()
    h = Harness(name="t", middleware=[metrics])

    @h.tool()
    async def ping() -> str:
        return "pong"

    client = HarnessTestClient(h, principal=MockPrincipal(team="finance"))
    await client.call("ping")
    await client.call("ping")

    if metrics.prometheus_available:
        # Prometheus backend: snapshot is empty, but the registry is populated.
        assert metrics.registry is not None
    else:
        snap = metrics.snapshot()
        total = sum(snap["tool_calls_total"].values())
        assert total == 2
        assert snap["tool_call_duration_seconds_count"]["ping"] == 2


async def test_metrics_snapshot_counts_errors():
    metrics = Metrics()
    h = Harness(name="t", middleware=[metrics])

    @h.tool()
    async def boom() -> None:
        raise ValueError("kaboom")

    client = HarnessTestClient(h, principal=MockPrincipal(team="finance"))
    with contextlib.suppress(ValueError):
        await client.call("boom")

    if not metrics.prometheus_available:
        snap = metrics.snapshot()
        assert snap["tool_call_errors_total"]["boom,finance"] == 1


def test_json_formatter_merges_extra_and_exception_fields():
    formatter = JSONFormatter()
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord(
            name="test.formatter",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="failed",
            args=(),
            exc_info=sys.exc_info(),
        )
    record.trace_id = "abc123"

    payload = json.loads(formatter.format(record))

    assert payload["level"] == "error"
    assert payload["message"] == "failed"
    assert payload["trace_id"] == "abc123"
    assert "ValueError" in payload["exception"]


def test_get_json_logger_is_idempotent():
    logger = get_json_logger("test.json_logger_idempotent")
    assert len(logger.handlers) == 1

    same_logger = get_json_logger("test.json_logger_idempotent")

    assert same_logger is logger
    assert len(same_logger.handlers) == 1


def test_metrics_registry_none_without_prometheus():
    metrics = Metrics()
    if not metrics.prometheus_available:
        assert metrics.registry is None


def test_in_memory_metrics_backend_does_not_retain_a_value_per_observation():
    backend = _InMemoryBackend()
    for i in range(1000):
        backend.observe_duration("ping", 0.001 * i)

    # Aggregated on the way in: two entries for the tool, not 1000 floats.
    assert backend.duration_count == {"ping": 1000}
    assert backend.duration_sum["ping"] == pytest.approx(sum(0.001 * i for i in range(1000)))
    assert not hasattr(backend, "durations")

    snap = backend.snapshot()
    assert snap["tool_call_duration_seconds_count"]["ping"] == 1000
    assert snap["tool_call_duration_seconds_sum"]["ping"] == pytest.approx(
        backend.duration_sum["ping"]
    )
