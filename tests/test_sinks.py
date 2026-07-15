"""Tests for the sink-resolution helper."""

from __future__ import annotations

import io
import json
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from mcp_harness.governance.sinks import (
    CallableSink,
    HTTPSink,
    JSONLSink,
    NullSink,
    StdoutSink,
    resolve_sink,
)


class _FakeRecord:
    def to_dict(self) -> dict[str, str]:
        return {"event": "test"}


def test_resolve_sink_rejects_unsupported_type() -> None:
    with pytest.raises(TypeError, match="Cannot interpret"):
        resolve_sink(123)  # type: ignore[arg-type]


def test_resolve_sink_defaults_passthrough_and_callable() -> None:
    default = resolve_sink(None)
    assert isinstance(default, StdoutSink)
    assert default._stream is sys.stdout

    existing = NullSink()
    assert resolve_sink(existing) is existing

    wrapped = resolve_sink(lambda record: None)
    assert isinstance(wrapped, CallableSink)


def test_resolve_sink_string_uris(tmp_path: Path) -> None:
    jsonl = resolve_sink(f"jsonl://{tmp_path / 'audit.jsonl'}")
    assert isinstance(jsonl, JSONLSink)
    assert jsonl.path == tmp_path / "audit.jsonl"

    stdout = resolve_sink("stdout://")
    assert isinstance(stdout, StdoutSink)
    assert stdout._stream is sys.stdout

    stderr = resolve_sink("stderr")
    assert isinstance(stderr, StdoutSink)
    assert stderr._stream is sys.stderr

    bare_path = resolve_sink(str(tmp_path / "bare.jsonl"))
    assert isinstance(bare_path, JSONLSink)
    assert bare_path.path == tmp_path / "bare.jsonl"

    http_sink = resolve_sink("http://example.invalid/ingest")
    assert isinstance(http_sink, HTTPSink)
    assert http_sink.url == "http://example.invalid/ingest"

    https_sink = resolve_sink("https://example.invalid/ingest")
    assert isinstance(https_sink, HTTPSink)


async def test_null_sink_emit_and_default_aclose() -> None:
    sink = NullSink()
    assert await sink.emit(_FakeRecord()) is None
    assert await sink.aclose() is None


async def test_stdout_sink_emit_writes_json_line() -> None:
    stream = io.StringIO()
    sink = StdoutSink(stream=stream)
    await sink.emit(_FakeRecord())
    assert stream.getvalue() == '{"event":"test"}\n'


async def test_jsonl_sink_emit_appends_line(tmp_path: Path) -> None:
    sink = JSONLSink(tmp_path / "nested" / "records.jsonl")
    await sink.emit(_FakeRecord())
    await sink.emit(_FakeRecord())
    assert sink.path.read_text(encoding="utf-8") == '{"event":"test"}\n' * 2


async def test_callable_sink_emit_supports_sync_and_async() -> None:
    seen: list[dict[str, str]] = []
    sync_sink = CallableSink(seen.append)
    await sync_sink.emit(_FakeRecord())
    assert seen == [{"event": "test"}]

    async def async_fn(record_dict: dict[str, str]) -> None:
        seen.append(record_dict)

    async_sink = CallableSink(async_fn)
    await async_sink.emit(_FakeRecord())
    assert seen == [{"event": "test"}, {"event": "test"}]


class _CapturingHandler(BaseHTTPRequestHandler):
    """Records each POST's path, headers, and JSON body on the class itself."""

    received: list[dict[str, object]] = []

    def do_POST(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        length = int(self.headers["Content-Length"])
        body = self.rfile.read(length)
        _CapturingHandler.received.append(
            {
                "path": self.path,
                "content_type": self.headers.get("Content-Type"),
                "custom_header": self.headers.get("X-Custom"),
                "json": json.loads(body),
            }
        )
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: object) -> None:  # keep test output quiet
        pass


@pytest.fixture
def http_server() -> Iterator[str]:
    _CapturingHandler.received = []
    server = HTTPServer(("127.0.0.1", 0), _CapturingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


async def test_http_sink_posts_json_body(http_server: str) -> None:
    sink = HTTPSink(f"{http_server}/ingest")
    await sink.emit(_FakeRecord())

    assert len(_CapturingHandler.received) == 1
    received = _CapturingHandler.received[0]
    assert received["path"] == "/ingest"
    assert received["content_type"] == "application/json"
    assert received["json"] == {"event": "test"}


async def test_http_sink_sends_custom_headers(http_server: str) -> None:
    sink = HTTPSink(f"{http_server}/ingest", headers={"X-Custom": "abc123"})
    await sink.emit(_FakeRecord())

    assert _CapturingHandler.received[0]["custom_header"] == "abc123"


async def test_http_sink_via_resolve_sink_round_trip(http_server: str) -> None:
    sink = resolve_sink(f"{http_server}/ingest-resolved")
    assert isinstance(sink, HTTPSink)
    await sink.emit(_FakeRecord())

    assert _CapturingHandler.received[0]["path"] == "/ingest-resolved"
