# Changelog

All notable changes to `mcp-harness` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0] - 2026-08-01

### Added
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
- `HTTPSink` retries transient delivery failures (connection errors, timeouts, `429`, `5xx`) with
  exponential backoff — `retries=2`, `backoff=0.5` by default, both configurable. Other `4xx`
  responses still raise immediately.
- `InMemoryQuotaStore(idle_ttl=..., sweep_every=...)` and a public `sweep()`.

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

### Changed
- `AllowList` denials name the argument(s) whose constraints failed instead of a flat "argument
  constraints not satisfied". Names only — rejected values are never echoed into the error.
- README: modules table lists `doctor`, new "Shutting down cleanly" section, `doctor` sample
  output under optional integrations, and a Troubleshooting entry for extras that look inactive.

## [0.3.0] - 2026-07-12

### Added
- **`HTTPSink`** — POSTs each cost/audit record as JSON to a webhook URL via
  `urllib.request` (no new dependency). Wired into `resolve_sink()` so `"http://..."` /
  `"https://..."` sink strings work like the existing `"jsonl://"` shorthand.
- **`SchemaGuard`** — new policy middleware validating tool call arguments against a JSON
  Schema (required fields, types, ranges, patterns, ...), complementing `AllowList`'s
  per-argument allow-lists. Requires `pip install 'mcp-harness[schema]'`.
- `examples/schema_guarded_webhook_server.py` — `SchemaGuard` + `HTTPSink` together;
  `--demo` mode runs against a real local HTTP collector.
- `daily-rollup --json` now includes a `_total` aggregate key alongside the per-group
  breakdown, so scripted consumers don't have to sum it themselves.
- `.github/CODEOWNERS`.
- README "Troubleshooting" section (missing-extra errors, `mcp-harness` not on `PATH`,
  stdio + `StdoutSink` corruption, why governance rejections raise `PolicyDenied` /
  `QuotaExceeded` / `AuthenticationError`).

### Changed
- README modules table and Compatibility notes mention `RedisQuotaStore`, `HTTPSink`,
  `SchemaGuard`, and `daily-rollup --json`.

## [0.2.0] - 2026-07-10

### Added
- **`RedisQuotaStore`** is now a real, working distributed backend for `Quotas` instead of a
  `NotImplementedError` stub. Rate checks and concurrency slots each run as a single atomic Lua
  script (`EVAL`), so limits hold correctly across multiple server processes/hosts sharing one
  Redis instance. Requires `pip install 'mcp-harness[redis]'`.
- `examples/redis_quota_server.py` — a governed server sharing quotas across simulated workers via
  `RedisQuotaStore`; `--demo` mode runs against `fakeredis`, no real Redis needed to try it.
- `.github/dependabot.yml` — weekly dependency updates for `pip` and GitHub Actions.
- `SECURITY.md` — vulnerability disclosure policy (GitHub private reporting).
- GitHub issue templates (bug report, feature request) and a pull request template.
- Python 3.14 added to the CI test matrix.
- `.pre-commit-config.yaml` (ruff check + mypy) and a "Local checks" section in
  `CONTRIBUTING.md` explaining `pre-commit install`.

### Fixed
- `RedisQuotaStore._not_implemented()` now returns the `NotImplementedError` instead of raising it
  directly, so callers can `raise self._not_implemented()` as intended instead of the method
  raising before it can be returned.
- `mypy` no longer depends on `redis` (or its stubs) happening to be installed to type-check
  cleanly — added a `[[tool.mypy.overrides]]` entry for `redis.*` alongside the
  `TYPE_CHECKING`-only import in `RedisQuotaStore`.

### Changed
- `OTELTracing` explicitly declares `self._tracer` typing so the optional-`otel` no-op path type
  checks cleanly.
- README: documented `Harness.from_fastmcp` and the `wrap`/`init` CLI commands, and cleaned up the
  `daily-rollup` sample output, and noted `RedisQuotaStore`'s new status under Compatibility & status.
- Expanded test coverage across audit, auth, CLI, cost tracking, observability, pipeline, policy,
  quotas (including the new `RedisQuotaStore`), resilience, and sinks.
- `.gitignore` now excludes local `mcp-harness-DESIGN.md` scratch notes.
- CI now caches pip dependencies via `actions/setup-python`'s built-in cache for faster runs.
- `testing.fixtures.make_principal` / `harness_client` pytest fixtures now declare precise
  `Protocol`-based return types instead of being implicitly untyped.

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

[Unreleased]: https://github.com/nagenshukla/mcp-harness/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/nagenshukla/mcp-harness/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/nagenshukla/mcp-harness/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/nagenshukla/mcp-harness/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/nagenshukla/mcp-harness/releases/tag/v0.1.0
