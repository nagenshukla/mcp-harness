"""The daily-rollup CLI."""

from __future__ import annotations

import importlib.metadata
import json

from packaging.version import Version

from mcp_harness import __version__, cli
from mcp_harness.cli import main

_RECORDS = [
    {"timestamp": "2026-06-27T10:00:00Z", "tool": "search", "cost_center": "finance",
     "team": "finance", "input_tokens": 100, "output_tokens": 50, "cost_usd": 0.5},
    {"timestamp": "2026-06-27T11:00:00Z", "tool": "list", "cost_center": "finance",
     "team": "finance", "input_tokens": 200, "output_tokens": 100, "cost_usd": 1.0},
    {"timestamp": "2026-06-27T12:00:00Z", "tool": "search", "cost_center": "platform",
     "team": "platform", "input_tokens": 10, "output_tokens": 5, "cost_usd": 0.05},
    {"timestamp": "2026-06-26T09:00:00Z", "tool": "search", "cost_center": "finance",
     "team": "finance", "input_tokens": 999, "output_tokens": 999, "cost_usd": 9.0},
]


def _write_jsonl(tmp_path):
    path = tmp_path / "costs.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in _RECORDS) + "\n", encoding="utf-8")
    return path


def test_daily_rollup_table(tmp_path, capsys):
    path = _write_jsonl(tmp_path)
    rc = main(["daily-rollup", str(path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "finance" in out and "platform" in out
    assert "TOTAL" in out


def test_daily_rollup_json_grouped_by_team(tmp_path, capsys):
    path = _write_jsonl(tmp_path)
    rc = main(["daily-rollup", str(path), "--group-by", "team", "--json"])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out)
    # finance: 0.5 + 1.0 + 9.0 across all dates
    assert round(data["finance"]["cost_usd"], 2) == 10.5
    assert data["finance"]["calls"] == 3
    assert data["platform"]["calls"] == 1


def test_daily_rollup_json_includes_total_aggregate(tmp_path, capsys):
    path = _write_jsonl(tmp_path)
    rc = main(["daily-rollup", str(path), "--group-by", "team", "--json"])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out)

    assert "_total" in data
    total = data["_total"]
    assert total["calls"] == data["finance"]["calls"] + data["platform"]["calls"]
    assert round(total["cost_usd"], 2) == round(
        data["finance"]["cost_usd"] + data["platform"]["cost_usd"], 2
    )
    assert total["input_tokens"] == (
        data["finance"]["input_tokens"] + data["platform"]["input_tokens"]
    )
    assert total["output_tokens"] == (
        data["finance"]["output_tokens"] + data["platform"]["output_tokens"]
    )
    assert set(total["tools"]) == set(data["finance"]["tools"]) | set(data["platform"]["tools"])


def test_daily_rollup_skips_blank_and_malformed_lines(tmp_path, capsys):
    path = tmp_path / "costs.jsonl"
    path.write_text(
        json.dumps(_RECORDS[0]) + "\n\nnot json\n" + json.dumps(_RECORDS[1]) + "\n",
        encoding="utf-8",
    )
    rc = main(["daily-rollup", str(path), "--group-by", "team", "--json"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "warning: skipping malformed line 3" in captured.err
    data = json.loads(captured.out)
    assert data["finance"]["calls"] == 2


def test_daily_rollup_no_matches_prints_message(tmp_path, capsys):
    path = _write_jsonl(tmp_path)
    rc = main(["daily-rollup", str(path), "--date", "2099-01-01"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "No cost records matched." in out


def test_daily_rollup_missing_file_reports_error_not_traceback(tmp_path, capsys):
    rc = main(["daily-rollup", str(tmp_path / "nope.jsonl")])
    captured = capsys.readouterr()
    assert rc == 2
    assert "no such cost file" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""


def test_daily_rollup_directory_path_reports_error(tmp_path, capsys):
    rc = main(["daily-rollup", str(tmp_path)])
    captured = capsys.readouterr()
    assert rc == 2
    assert "error:" in captured.err


def test_daily_rollup_date_filter(tmp_path, capsys):
    path = _write_jsonl(tmp_path)
    rc = main(["daily-rollup", str(path), "--group-by", "team", "--date", "2026-06-27", "--json"])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out)
    # The 2026-06-26 record is excluded -> finance is 0.5 + 1.0.
    assert round(data["finance"]["cost_usd"], 2) == 1.5
    assert data["finance"]["calls"] == 2


def test_doctor_reports_version_and_extras(capsys):
    rc = main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"mcp-harness {__version__}" in out
    assert "python" in out
    # Every extra is listed, installed or not, with what it unlocks.
    for extra in ("server", "otel", "metrics", "tokens", "redis", "schema", "auth"):
        assert extra in out


def test_doctor_marks_a_missing_extra_and_suggests_the_install(monkeypatch, capsys):
    real_find_spec = cli.importlib.util.find_spec

    def fake_find_spec(name, *args, **kwargs):
        if name == "tiktoken":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(cli.importlib.util, "find_spec", fake_find_spec)
    rc = main(["doctor"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "[ ] tokens" in out
    assert "mcp-harness[" in out and "tokens" in out


def test_doctor_handles_an_extra_present_without_distribution_metadata(monkeypatch, capsys):
    def fake_version(dist_name):
        raise cli.importlib.metadata.PackageNotFoundError(dist_name)

    monkeypatch.setattr(cli.importlib.metadata, "version", fake_version)
    rc = main(["doctor"])
    out = capsys.readouterr().out

    assert rc == 0
    # A module importable from source (no dist-info) still reads as present, not missing.
    assert "installed" in out


def test_version_is_resolved_from_package_metadata():
    # __version__ is derived (hatch-vcs -> tag -> installed metadata), not hardcoded, so guard
    # against the not-installed fallback silently becoming the reported version.
    assert __version__ == importlib.metadata.version("mcp-harness")
    assert __version__ != "0.0.0+unknown"
    # Any PEP 440 form is fine -- a tagged build is "0.2.0", between tags it's a dev version
    # like "0.2.1.dev4+g19047dd", and a checkout without tags gives "0.1.dev1+g19047dd".
    Version(__version__)  # raises InvalidVersion if it is not parseable
