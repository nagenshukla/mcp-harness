# Contributing to mcp-harness

Thanks for your interest! This is a small, focused library — the goal is to do a few things well.

## Development setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    |    Unix: source .venv/bin/activate
pip install -e ".[dev]"
```

The `dev` extra includes the MCP SDK, pytest, ruff, mypy, and the build tooling.

## Checks

Run the same checks CI does before opening a PR:

```bash
ruff check .      # lint
mypy src          # type check
pytest -q         # tests
```

Tests should pass both with and without the MCP SDK installed — the core pipeline must never
hard-depend on `mcp`. The FastMCP integration tests auto-skip when `mcp` is absent.

### Local checks (pre-commit)

To run `ruff` and `mypy` automatically before each commit instead of remembering to run them by
hand:

```bash
pip install pre-commit
pre-commit install
```

After that, `git commit` runs the same lint/type checks CI enforces; a failing hook aborts the
commit so you can fix it before it ever reaches a PR. Run `pre-commit run --all-files` to check
the whole tree on demand.

## Design principles

- **Decoupled core.** Everything under `mcp_harness.core` and the middleware must work without the
  MCP SDK. Import `mcp` lazily, inside functions, behind `Harness.mcp_available()`.
- **Opt-in, composable middleware.** Each layer is independently useful and testable. Prefer
  subclassing `BaseMiddleware` (gate/transform) or `RecordingMiddleware` (observe).
- **Optional integrations degrade gracefully.** OpenTelemetry, Prometheus, tiktoken, and JWT are
  optional extras; absence is a warning + fallback, never an import error.
- **Don't break MCP wire-compatibility.** No protocol changes.

## Cutting a release

**The tag is the version.** `hatch-vcs` derives it at build time, so there is nothing to bump
in `pyproject.toml` or `mcp_harness.__version__` — a tag and a released version cannot disagree.

1. In `CHANGELOG.md`, rename the `## [Unreleased]` heading to `## [X.Y.Z] - <today>`, add a
   fresh empty `## [Unreleased]` above it, and update the link refs at the bottom. Merge to
   `main`.
2. Tag the merge commit on `main` and push: `git tag v0.2.0 && git push origin v0.2.0` — or
   create the same tag through the GitHub *Releases* UI with `Target: main`. Either fires the
   workflow. The leading `v` is required.
3. The `release.yml` workflow builds and publishes to PyPI via Trusted Publishing (no tokens).
   This requires a one-time trusted-publisher setup on the PyPI project settings page.

A PyPI version is immutable: if a publish half-succeeds, that number is spent and the fix is
`X.Y.Z+1`, not a re-upload.

Between tags, builds and `mcp-harness --version` report a dev version like
`0.2.1.dev4+g19047dd`. In an editable install the reported version is whatever was current when
you last ran `pip install -e .`, so re-run it if you need `--version` to be accurate locally.

## License

By contributing you agree your contributions are licensed under [Apache-2.0](LICENSE).
