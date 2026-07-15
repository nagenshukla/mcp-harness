---
name: Feature request
about: Suggest a new capability for mcp-harness
title: "[Feature] "
labels: enhancement
---

**What's the use case?**
What are you trying to do, and why doesn't the current API cover it? mcp-harness is
scoped to auth, observability, cost attribution, quotas, audit, policy, resilience, and
testing for MCP servers — see the README's "Scope" section for what's out of bounds.

**Proposed API shape**
Sketch what using it would look like, e.g. a new middleware or constructor argument:

```python
harness = Harness(
    middleware=[
        YourNewMiddleware(...),
    ],
)
```

**Alternatives considered**
Any workarounds you're using today, or other designs you considered.

**Additional context**
Anything else relevant (links, prior art in other MCP tooling, etc.).
