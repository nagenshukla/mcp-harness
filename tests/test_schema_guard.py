"""Tests for the JSON Schema argument validation middleware."""

from __future__ import annotations

import pytest

from mcp_harness import Harness, PolicyDenied
from mcp_harness.policy import SchemaGuard
from mcp_harness.testing import HarnessTestClient, MockPrincipal

REFUND_SCHEMA = {
    "type": "object",
    "properties": {
        "customer_id": {"type": "string"},
        "amount_usd": {"type": "number", "minimum": 0},
    },
    "required": ["customer_id", "amount_usd"],
}


def _build(schemas):
    h = Harness(name="t", middleware=[SchemaGuard(schemas)])

    @h.tool()
    async def issue_refund(customer_id: str, amount_usd: float) -> dict:
        return {"customer_id": customer_id, "amount_usd": amount_usd}

    @h.tool()
    async def unguarded(x: int) -> int:
        return x

    return h


async def test_valid_arguments_pass_through():
    h = _build({"issue_refund": REFUND_SCHEMA})
    client = HarnessTestClient(h, principal=MockPrincipal("u1"))
    result = await client.call("issue_refund", {"customer_id": "c1", "amount_usd": 10.0})
    assert result == {"customer_id": "c1", "amount_usd": 10.0}


async def test_type_violation_is_denied():
    h = _build({"issue_refund": REFUND_SCHEMA})
    client = HarnessTestClient(h, principal=MockPrincipal("u1"))
    with pytest.raises(PolicyDenied, match="amount_usd"):
        await client.call("issue_refund", {"customer_id": "c1", "amount_usd": "not-a-number"})


async def test_range_violation_is_denied():
    h = _build({"issue_refund": REFUND_SCHEMA})
    client = HarnessTestClient(h, principal=MockPrincipal("u1"))
    with pytest.raises(PolicyDenied, match="minimum"):
        await client.call("issue_refund", {"customer_id": "c1", "amount_usd": -5})


async def test_missing_required_field_is_denied():
    h = _build({"issue_refund": REFUND_SCHEMA})
    client = HarnessTestClient(h, principal=MockPrincipal("u1"))
    with pytest.raises(PolicyDenied, match="required"):
        await client.call("issue_refund", {"customer_id": "c1"})


async def test_tool_without_registered_schema_is_unvalidated():
    h = _build({"issue_refund": REFUND_SCHEMA})
    client = HarnessTestClient(h, principal=MockPrincipal("u1"))
    assert await client.call("unguarded", {"x": 1}) == 1


async def test_denial_error_names_the_tool():
    h = _build({"issue_refund": REFUND_SCHEMA})
    client = HarnessTestClient(h, principal=MockPrincipal("u1"))
    with pytest.raises(PolicyDenied) as exc_info:
        await client.call("issue_refund", {"customer_id": "c1"})
    assert exc_info.value.tool == "issue_refund"
