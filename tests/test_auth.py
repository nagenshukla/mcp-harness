"""Authentication backends and the auth middleware."""

from __future__ import annotations

import pytest

from mcp_harness import AuthenticationError, Harness
from mcp_harness.auth import AnonymousAuth, APIKeyAuth, ChainedAuth


def _harness_with(auth) -> Harness:
    h = Harness(name="t", auth=auth)

    @h.tool()
    async def whoami(_marker: str = "x") -> str:
        return "ok"

    return h


async def test_api_key_resolves_principal_from_header():
    auth = APIKeyAuth(keys={"sk-1": {"id": "svc-a", "team": "finance", "scopes": ["mcp.tools"]}})
    principal = await auth.authenticate({"x-api-key": "sk-1"})
    assert principal is not None
    assert principal.id == "svc-a"
    assert principal.team == "finance"
    assert principal.has_scope("mcp.tools")


async def test_api_key_header_lookup_is_case_insensitive():
    # HTTP transports may normalise header case differently (X-API-Key, X-Api-Key, ...);
    # the key must still resolve regardless of how the header name is cased.
    auth = APIKeyAuth(keys={"sk-1": {"id": "svc-a"}})
    for header_name in ("X-API-Key", "X-Api-Key", "X-API-KEY"):
        principal = await auth.authenticate({header_name: "sk-1"})
        assert principal is not None
        assert principal.id == "svc-a"


async def test_api_key_missing_or_wrong_is_rejected():
    h = _harness_with(APIKeyAuth(keys={"sk-1": {"id": "svc-a"}}))
    with pytest.raises(AuthenticationError):
        await h.dispatch("whoami", {}, headers={})  # no key
    with pytest.raises(AuthenticationError):
        await h.dispatch("whoami", {}, headers={"x-api-key": "nope"})


async def test_api_key_rotation_add_and_revoke():
    auth = APIKeyAuth(keys={})
    assert await auth.authenticate({"x-api-key": "sk-new"}) is None
    auth.add_key("sk-new", {"id": "svc-new"})
    assert (await auth.authenticate({"x-api-key": "sk-new"})).id == "svc-new"
    auth.revoke_key("sk-new")
    assert await auth.authenticate({"x-api-key": "sk-new"}) is None


async def test_api_key_loader_supersedes_static_keys():
    current = {"sk-a": {"id": "svc-a"}}
    auth = APIKeyAuth(keys={"sk-stale": {"id": "svc-stale"}}, key_loader=lambda: current)
    assert await auth.authenticate({"x-api-key": "sk-stale"}) is None
    assert (await auth.authenticate({"x-api-key": "sk-a"})).id == "svc-a"
    current["sk-b"] = {"id": "svc-b"}
    assert (await auth.authenticate({"x-api-key": "sk-b"})).id == "svc-b"


async def test_api_key_principal_factory_overrides_default_mapping():
    def make_principal(key, info):
        from mcp_harness.core.principal import Principal

        return Principal(id=f"custom:{info['id']}", auth_method="api_key")

    auth = APIKeyAuth(keys={"sk-1": {"id": "svc-a"}}, principal_factory=make_principal)
    principal = await auth.authenticate({"x-api-key": "sk-1"})
    assert principal is not None
    assert principal.id == "custom:svc-a"


async def test_anonymous_default_allows_calls():
    h = _harness_with(AnonymousAuth())
    assert await h.dispatch("whoami", {}, headers={}) == "ok"


async def test_chained_falls_back_to_anonymous():
    auth = ChainedAuth([APIKeyAuth(keys={"sk-1": {"id": "svc-a"}}), AnonymousAuth()])
    # Valid key -> first backend wins.
    assert (await auth.authenticate({"x-api-key": "sk-1"})).id == "svc-a"
    # No key -> anonymous fallback.
    anon = await auth.authenticate({})
    assert anon is not None and anon.anonymous


async def test_chained_rejects_empty_backends():
    with pytest.raises(ValueError):
        ChainedAuth([])


async def test_chained_returns_none_when_all_backends_fail():
    auth = ChainedAuth([APIKeyAuth(keys={"sk-1": {"id": "svc-a"}})])
    assert await auth.authenticate({}) is None


async def test_injected_principal_bypasses_auth():
    from mcp_harness.testing import MockPrincipal

    h = _harness_with(APIKeyAuth(keys={"sk-1": {"id": "svc-a"}}))
    # No headers, but an explicit principal -> auth is skipped.
    result = await h.dispatch("whoami", {}, principal=MockPrincipal("tester"))
    assert result == "ok"
