"""JSON Schema validation for tool call arguments.

Complements :class:`~mcp_harness.policy.AllowList`'s argument allow-lists: where
``AllowList`` checks a handful of argument values against a permitted set, ``SchemaGuard``
validates the *whole* argument payload against an arbitrary JSON Schema -- required fields,
types, string patterns, numeric ranges, and so on.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..core.context import NextCall, ToolCallContext
from ..core.middleware import BaseMiddleware
from ..errors import HarnessError, PolicyDenied


def _require_jsonschema() -> Any:
    try:
        import jsonschema
    except ImportError as exc:  # pragma: no cover - exercised only without the extra installed
        raise HarnessError(
            "SchemaGuard requires jsonschema. Install it with:  pip install 'mcp-harness[schema]'."
        ) from exc
    return jsonschema


class SchemaGuard(BaseMiddleware):
    """Reject a call if its arguments don't validate against the tool's JSON Schema.

    Args:
        schemas: ``{tool_name: json_schema}``. Tools with no registered schema are not
            validated and pass through unchanged -- register schemas only for the tools
            you want guarded.

    Requires ``pip install 'mcp-harness[schema]'`` (jsonschema).
    """

    name = "schema_guard"

    def __init__(self, schemas: Mapping[str, Mapping[str, Any]]) -> None:
        super().__init__()
        self._jsonschema = _require_jsonschema()
        self._schemas: dict[str, Mapping[str, Any]] = dict(schemas)

    async def __call__(self, ctx: ToolCallContext, call_next: NextCall) -> Any:
        schema = self._schemas.get(ctx.tool)
        if schema is None:
            return await call_next(ctx)
        try:
            self._jsonschema.validate(instance=ctx.arguments, schema=schema)
        except self._jsonschema.exceptions.ValidationError as exc:
            path = "/".join(str(p) for p in exc.path) or "<root>"
            raise PolicyDenied(
                ctx.tool, f"argument schema violation at '{path}': {exc.message}"
            ) from exc
        return await call_next(ctx)


__all__ = ["SchemaGuard"]
