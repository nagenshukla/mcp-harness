# Changelog

All notable changes to `mcp-harness` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-08-05

First release since 0.1.1, and a large one: the extension points that shipped as stubs in
0.1.x (`RedisQuotaStore`, `SchemaGuard`, cloud-ish sinks) are now real implementations, and
the governance layers were hardened against their own failure modes.

### Added
- **`RedisQuotaStore`** is now a real, working distributed backend for `Quotas` instead of a
  `NotImplementedError` stub. Rate checks and concurrency slots each run as a single atomic Lua
  script (`EVAL`), so limits hold correctly across multiple server processes/hosts sharing one
  Redis instance. Requires `pip install 'mcp-harness[redis]'`.
- **`HTTPSink`** — POSTs each cost/audit record as JSON to a webhook URL via `urllib.request`
  (no new dependency). Wired into `resolve_sink()` so `"http://..."` / `"https://..."` sink
  strings work like the existing `"jsonl://"` shorthand. Transient delivery failures
  (connection errors, timeouts, `429`, `5xx`) are retried with exponential backoff —
  `retries=2`, `backoff=0.5` by default, both configurable — while other `4xx` responses raise
  immediately.
- **`SchemaGuard`** — new policy middleware validating tool call arguments against a JSON
  Schema (required fields, types, ranges, patterns, ...), complementing `AllowList`'s
  per-argument allow-lists. Requires `pip install 'mcp-harness[schema]'`.
- **`Harness.aclose()`** and async-context-manager support (`async with Harness(...)`) — closes
  every middleware that defines `aclose()`, draining `AuditLog`'s background queue and closing
  sinks so buffered records aren't lost at shutdown. A layer that fails to close warns and no
  longer prevents the rest from closing.
- **`mcp-harness doctor`** — reports the installed version, the interpreter running it, and each
  optional extra with an `[x]`/`[ ]` marker (installed distribution + version, or what it
  unlocks), plus the `pip install 'mcp-harness[...]'` line for anything missing.
- **`ToolNotFound`** — dispatching an unknown tool now raises a typed error listing the
  registered tools instead of a bare `KeyError`. It subclasses both `HarnessError` and
  `KeyError`, so existing `except KeyError` handlers are unaffected.
- `daily-rollup --json` now includes a `_total` aggregate key alongside the per-group
  breakdown, so scripted consumers don't have to sum it themselves.
- `InMemoryQuotaStore(idle_ttl=..., sweep_every=...)` and a public `sweep()`.
- Examples: `examples/redis_quota_server.py` (quotas shared across simulated workers, `--demo`
  runs against `fakeredis`) and `examples/schema_guarded_webhook_server.py` (`SchemaGuard` +
  `HTTPSink`, `--demo` runs against a real local HTTP collector).
- Repo and CI hygiene: `.github/dependabot.yml`, `SECURITY.md`, issue and pull request
  templates, `.github/CODEOWNERS`, `.pre-commit-config.yaml` (ruff + mypy) with a "Local checks"
  section in `CONTRIBUTING.md`, and Python 3.14 in the CI test matrix.

### Fixed
- A failing cost sink no longer fails the tool call. `CostTracking` awaited `sink.emit()`
  unguarded, so an unreachable webhook or a full disk turned an already-successful call into an
  error; it now warns and drops the record, matching `AuditLog`. A sink failure also can't mask
  the tool's own exception.
- `Metrics`' in-memory backend (the default without `prometheus-client`) kept every observed
  duration in a list, growing by a float per call for the life of the process. Durations are now
  accumulated as a running count and sum — what the histogram exposition needs — so memory is
  bounded by label cardinality. `snapshot()`'s output shape is unchanged.
- `InMemoryQuotaStore` accumulated a token bucket per rate-limit key forever, so servers seeing
  many distinct principals (per-user JWT subjects, rotating service identities) grew steadily.
  Idle, fully-refilled buckets — indistinguishable from freshly created ones, so dropping them
  changes no decision — are now swept periodically.
- `mcp-harness daily-rollup` on a missing or unreadable file printed a `FileNotFoundError`
  traceback; it now reports a one-line `error: ...` on stderr and exits 2.
- `mypy` no longer depends on `redis` (or its stubs) happening to be installed to type-check
  cleanly — added a `[[tool.mypy.overrides]]` entry for `redis.*` alongside the
  `TYPE_CHECKING`-only import in `RedisQuotaStore`.

### Changed
- `AllowList` denials name the argument(s) whose constraints failed instead of a flat "argument
  constraints not satisfied". Names only — rejected values are never echoed into the error.
- README: modules table covers `RedisQuotaStore`, `HTTPSink`, `SchemaGuard`, `daily-rollup
  --json`, and `doctor`; new "Troubleshooting" and "Shutting down cleanly" sections; `doctor`
  sample output under optional integrations; `RedisQuotaStore`'s new status under
  Compatibility & status.
- **The git tag is now the single source of the version.** `hatch-vcs` derives it at build time,
  so `pyproject.toml` declares `dynamic = ["version"]` and `mcp_harness.__version__` reads
  installed package metadata instead of a hardcoded literal — releasing is a tag, with nothing
  to bump and nothing that can drift out of sync. Between tags, builds report a dev version
  (`0.2.1.dev4+g19047dd`).
- CI caches pip dependencies via `actions/setup-python`'s built-in cache for faster runs.
- `testing.fixtures.make_principal` / `harness_client` pytest fixtures declare precise
  `Protocol`-based return types instead of being implicitly untyped.
- Test coverage expanded across audit, auth, CLI, cost tracking, observability, pipeline,
  policy, quotas (including `RedisQuotaStore`), resilience, sinks, and `SchemaGuard`.

## [0.1.1] - 2026-07-06

### Fixed
- `RedisQuotaStore._not_implemented()` now returns the `NotImplementedError` instead of raising it
  directly, so callers can `raise self._not_implemented()` as intended instead of the method
  raising before it can be returned.

### Changed
- `OTELTracing` explicitly declares `self._tracer` typing so the optional-`otel` no-op path type
  checks cleanly.
- README: documented `Harness.from_fastmcp` and the `wrap`/`init` CLI commands, and cleaned up the
  `daily-rollup` sample output.
- Expanded test coverage across audit, auth, CLI, cost tracking, observability, pipeline, policy,
  quotas, resilience, and sinks.
- `.gitignore` now excludes local `mcp-harness-DESIGN.md` scratch notes.

## [0.1.0] - 2026-06-27

Initial public release. v0.1 MVP plus the surrounding governance core.

### Added
- **Core** — `Harness` with an onion middleware pipeline that is fully decoupled from the MCP
  SDK. `@harness.tool()` registration, `harness.dispatch()` for direct/testing invocation, and
  `harness.run()` which integrates with the official `mcp` SDK (FastMCP) when installed.
- **`Harness.from_fastmcp(server, ...)`** — wrap an existing `FastMCP` server, routing its
  already-registered tools through the governance pipeline while preserving their input schemas.
  The one-line "add governance to the server I already have" path.
- **CLI scaffolding** — `mcp-harness wrap <server.py>` generates a governed companion file for an
  existing FastMCP server (original untouched), and `mcp-harness init [name]` scaffolds a new
  governed server.
- **Auth** — `AnonymousAuth` (default), `APIKeyAuth` (with rotation hook + principal resolver),
  `ChainedAuth`, and an experimental `AzureADAuth` (JWT validation, requires the `auth` extra).
- **Governance** — `CostTracking` (token counting, pluggable pricing, cost-center resolution,
  pluggable sinks), `Quotas` (per-principal token bucket, per-team caps, per-tool concurrency),
  and `AuditLog` (async, non-blocking, shape-only records).
- **Observability** — `StructuredLogging` (JSON + correlation ids), `OTELTracing` (optional,
  `otel` extra), `Metrics` (Prometheus when available, else in-memory).
- **Policy** — `AllowList` / `DenyList` (YAML-loadable, optional argument constraints) and a
  basic `PIIRedactor`.
- **Resilience** — `CircuitBreaker` and `Retry` decorators for individual tools.
- **Testing** — `HarnessTestClient`, `MockPrincipal`, and pytest fixtures (auto-registered as a
  pytest plugin).
- **CLI** — `mcp-harness daily-rollup` to produce per-cost-center spend reports from cost JSONL.
- Examples: `quickstart_server.py`, `local_governed_server.py`, `azure_governed_server.py`.

[Unreleased]: https://github.com/nagenshukla/mcp-harness/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/nagenshukla/mcp-harness/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/nagenshukla/mcp-harness/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/nagenshukla/mcp-harness/releases/tag/v0.1.0
