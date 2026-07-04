"""Tests for the sink-resolution helper."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

from mcp_harness.governance.sinks import CallableSink, JSONLSink, NullSink, StdoutSink, resolve_sink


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
