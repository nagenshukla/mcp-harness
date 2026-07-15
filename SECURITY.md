# Security Policy

## Supported Versions

`mcp-harness` is currently in beta (0.1.x). Security fixes are made against the latest
0.1.x release on PyPI. There is no long-term support branch yet — please stay on the
latest release.

| Version | Supported |
| ------- | --------- |
| 0.1.x   | Yes       |
| < 0.1   | No        |

Python 3.10+ is required; only actively supported Python versions (see `pyproject.toml`
classifiers) are considered for security testing.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for a suspected security vulnerability.

Instead, use GitHub's private vulnerability reporting feature on this repository:
[github.com/nagenshukla/mcp-harness/security/advisories/new](https://github.com/nagenshukla/mcp-harness/security/advisories/new).
This opens a private channel with the maintainer and lets us coordinate a fix and
disclosure timeline before any details become public.

When reporting, please include:

- A description of the vulnerability and its potential impact.
- Steps to reproduce, or a minimal repro server/config if applicable.
- Which `mcp-harness` module is affected (auth, quotas, cost tracking, policy, etc.).

## What to Expect

- An initial acknowledgement within a few days of the report.
- An assessment of severity and, if confirmed, a plan for a fix and release.
- Credit in the release notes / changelog, unless you'd prefer to remain anonymous.

## Scope

`mcp-harness` is middleware around the official MCP Python SDK. Vulnerabilities in the
`mcp` SDK itself, or in the MCP protocol specification, should be reported upstream
instead.
