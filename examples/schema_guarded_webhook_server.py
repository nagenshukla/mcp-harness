"""A governed MCP server combining SchemaGuard (argument validation) and HTTPSink (webhook
audit delivery).

``SchemaGuard`` rejects calls whose arguments don't match a tool's JSON Schema -- catching
malformed input before it reaches your tool, beyond what a simple allow-list can express
(required fields, types, numeric ranges, string patterns, ...). ``HTTPSink`` forwards audit
records to any HTTP endpoint (a log aggregator, SIEM, or your own ingestion service) with no
extra dependency beyond the standard library.

Requires ``pip install 'mcp-harness[schema]'`` for a real deployment.

Two ways to run it:

* ``python examples/schema_guarded_webhook_server.py`` -- serve over stdio (requires
  ``pip install 'mcp-harness[server,schema]'``); audit records POST to
  ``http://localhost:8080/audit`` by default (point ``--audit-url`` at your own collector).
* ``python examples/schema_guarded_webhook_server.py --demo`` -- drive it in-process with the
  bundled test client against a real local HTTP server, showing a valid call flow through to
  the webhook and an invalid one get rejected before the tool ever runs.
"""

from __future__ import annotations

import asyncio
import sys

from mcp_harness import Harness, PolicyDenied
from mcp_harness.governance import AuditLog
from mcp_harness.policy import SchemaGuard
from mcp_harness.testing import HarnessTestClient, MockPrincipal

ISSUE_REFUND_SCHEMA = {
    "type": "object",
    "properties": {
        "customer_id": {"type": "string", "minLength": 1},
        "amount_usd": {"type": "number", "exclusiveMinimum": 0},
        "region": {"type": "string", "enum": ["us", "eu", "apac"]},
    },
    "required": ["customer_id", "amount_usd", "region"],
}


def _build_harness(audit_url: str) -> Harness:
    harness = Harness(
        name="schema-guarded-webhook-mcp",
        middleware=[
            SchemaGuard({"issue_refund": ISSUE_REFUND_SCHEMA}),
            AuditLog(sink=audit_url),
        ],
    )

    @harness.tool()
    async def issue_refund(customer_id: str, amount_usd: float, region: str) -> dict:
        return {"customer_id": customer_id, "refunded_usd": amount_usd, "region": region}

    return harness


async def _demo() -> None:
    """Run a real local HTTP server as the audit collector and exercise both middlewares."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            received.append(json.loads(self.rfile.read(length)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    audit_url = f"http://127.0.0.1:{server.server_port}/audit"

    harness = _build_harness(audit_url)
    client = HarnessTestClient(harness, principal=MockPrincipal("svc-demo", team="finance"))

    print(f"Audit collector listening at {audit_url}\n")

    print("1. Valid call:")
    result = await client.call(
        "issue_refund", {"customer_id": "c-42", "amount_usd": 9.99, "region": "us"}
    )
    print("   ", result)

    print("2. Invalid call (amount_usd <= 0, rejected by SchemaGuard before the tool runs):")
    try:
        await client.call(
            "issue_refund", {"customer_id": "c-42", "amount_usd": -1, "region": "us"}
        )
    except PolicyDenied as exc:
        print("   ", exc)

    print("3. Invalid call (region not in enum):")
    try:
        await client.call(
            "issue_refund", {"customer_id": "c-42", "amount_usd": 9.99, "region": "mars"}
        )
    except PolicyDenied as exc:
        print("   ", exc)

    # Flush the async audit log so the webhook POST for call 1 has landed.
    for mw in harness._pipeline.middleware:  # type: ignore[attr-defined]
        if isinstance(mw, AuditLog):
            await mw.aclose()

    print(f"\nAudit collector received {len(received)} record(s) via HTTPSink:")
    for record in received:
        print("   ", record)

    server.shutdown()


if __name__ == "__main__":
    if "--demo" in sys.argv:
        asyncio.run(_demo())
    else:
        audit_url = "http://localhost:8080/audit"
        if "--audit-url" in sys.argv:
            audit_url = sys.argv[sys.argv.index("--audit-url") + 1]
        harness = _build_harness(audit_url)
        harness.run()
