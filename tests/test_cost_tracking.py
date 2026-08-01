"""Cost attribution: token counting, pricing, cost-center resolution, record emission."""

from __future__ import annotations

import pytest

from mcp_harness import Harness
from mcp_harness.governance import CostTracking, PricingModel, TokenCounter
from mcp_harness.governance.cost_tracking import ModelPrice, make_cost_center_resolver
from mcp_harness.governance.sinks import Sink
from mcp_harness.testing import HarnessTestClient, MockPrincipal


def test_token_counter_heuristic():
    counter = TokenCounter(chars_per_token=4.0)
    assert counter.count("") == 0
    assert counter.count_text("abcdefgh") == 2  # 8 chars / 4
    assert counter.count({"a": 1}) > 0


def test_token_counter_handles_none_and_unserializable():
    counter = TokenCounter(chars_per_token=4.0)
    # None is worth zero tokens, distinct from the empty string path.
    assert counter.count(None) == 0
    # A circular reference makes json.dumps raise; count() falls back to str(obj)
    # rather than propagating, so attribution never crashes on odd payloads.
    circular: list = []
    circular.append(circular)
    assert counter.count(circular) > 0


def test_token_counter_falls_back_when_tiktoken_missing():
    # tiktoken is not a core dependency; requesting a model/encoding without it
    # installed must fall back to the heuristic instead of raising.
    counter = TokenCounter(model="gpt-4", chars_per_token=4.0)
    assert counter._encoder is None
    assert counter.count_text("abcdefgh") == 2


def test_pricing_model_cost():
    price = ModelPrice(input_per_1k=2.0, output_per_1k=4.0)
    assert price.cost(1000, 500) == 2.0 + 2.0
    model = PricingModel.flat(input_per_1k=1.0, output_per_1k=1.0)
    assert model.cost("default", 1000, 1000) == 2.0


def test_cost_center_resolver_variants():
    p = MockPrincipal("u", team="finance")
    assert make_cost_center_resolver(None)(p) == "finance"
    assert make_cost_center_resolver({"finance": "CC-100"})(p) == "CC-100"
    assert make_cost_center_resolver(lambda pr: "custom")(p) == "custom"


def test_default_resolver_prefers_cost_center_claim_over_team():
    # An explicit cost_center claim takes precedence over the team.
    p = MockPrincipal("u", team="finance", cost_center="CC-EXPLICIT")
    assert make_cost_center_resolver(None)(p) == "CC-EXPLICIT"


def test_default_resolver_falls_back_to_unattributed():
    # No cost_center claim and no team -> the "unattributed" bucket.
    p = MockPrincipal("u")
    assert make_cost_center_resolver(None)(p) == "unattributed"


def test_mapping_resolver_uses_wildcard_for_unlisted_team():
    # A "*" entry catches teams not named explicitly in the mapping.
    resolve = make_cost_center_resolver({"finance": "CC-100", "*": "CC-OTHER"})
    assert resolve(MockPrincipal("u", team="platform")) == "CC-OTHER"


def test_resolver_rejects_unsupported_spec_type():
    with pytest.raises(TypeError, match="Cannot interpret"):
        make_cost_center_resolver(123)  # type: ignore[arg-type]


def test_yaml_path_resolver_reads_mapping_from_file(tmp_path):
    path = tmp_path / "cost_centers.yaml"
    path.write_text("finance: CC-100\n'*': CC-OTHER\n")
    resolve = make_cost_center_resolver(str(path))
    assert resolve(MockPrincipal("u", team="finance")) == "CC-100"
    assert resolve(MockPrincipal("u", team="platform")) == "CC-OTHER"


async def test_cost_record_emitted_with_attribution(list_sink):
    sink = list_sink
    h = Harness(
        name="t",
        middleware=[
            CostTracking(
                sink=sink,
                pricing=PricingModel.flat(input_per_1k=1.0, output_per_1k=1.0),
                cost_center_resolver={"finance": "CC-FINANCE"},
            )
        ],
    )

    @h.tool()
    async def search(q: str) -> dict:
        return {"hits": [1, 2, 3]}

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a", team="finance"))
    await client.call("search", {"q": "acme"})

    assert len(sink.records) == 1
    rec = sink.records[0]
    assert rec["tool"] == "search"
    assert rec["principal_id"] == "svc-a"
    assert rec["team"] == "finance"
    assert rec["cost_center"] == "CC-FINANCE"
    assert rec["input_tokens"] > 0
    assert rec["output_tokens"] > 0
    assert rec["cost_usd"] > 0
    assert rec["status"] == "ok"


async def test_cost_record_on_error_has_no_output_tokens(list_sink):
    sink = list_sink
    h = Harness(name="t", middleware=[CostTracking(sink=sink)])

    @h.tool()
    async def boom(q: str) -> dict:
        raise RuntimeError("fail")

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a", team="eng"))
    try:
        await client.call("boom", {"q": "x"})
    except RuntimeError:
        pass

    assert len(sink.records) == 1
    rec = sink.records[0]
    assert rec["status"] == "error"
    assert rec["output_tokens"] == 0
    assert rec["input_tokens"] > 0


async def test_failing_cost_sink_warns_but_does_not_fail_the_call():
    class BrokenSink(Sink):
        async def emit(self, record):
            raise ConnectionError("collector unreachable")

    h = Harness(name="t", middleware=[CostTracking(sink=BrokenSink())])

    @h.tool()
    async def search(q: str) -> dict:
        return {"hits": [1]}

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a", team="finance"))
    with pytest.warns(RuntimeWarning, match="cost sink failed"):
        result = await client.call("search", {"q": "acme"})

    # The tool ran and its result still reaches the caller.
    assert result == {"hits": [1]}


async def test_failing_cost_sink_does_not_mask_the_tools_own_error():
    class BrokenSink(Sink):
        async def emit(self, record):
            raise ConnectionError("collector unreachable")

    h = Harness(name="t", middleware=[CostTracking(sink=BrokenSink())])

    @h.tool()
    async def boom(q: str) -> dict:
        raise RuntimeError("tool failed")

    client = HarnessTestClient(h, principal=MockPrincipal("svc-a"))
    with pytest.warns(RuntimeWarning, match="cost sink failed"):
        with pytest.raises(RuntimeError, match="tool failed"):
            await client.call("boom", {"q": "x"})
