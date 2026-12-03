# Regression Hunter

**An AI agent that finds which change broke the driver.**

A driver engineer reports a bug. Regression Hunter searches the driver's git history and names the
commit that most likely caused it, with its evidence and a confidence level.

The project is built around measurement. It uses real bugs from the Linux kernel `mlx5` network
driver. Each fix commit carries a `Fixes:` line that names the commit that introduced the bug. That
gives a ground-truth answer to score the agent against.

> Status: early work in progress. See the roadmap below.

## Roadmap

**Phase 1: the core (command line)**

1. Project setup ✅
2. Get the `mlx5` driver history ✅
3. Dataset builder: real bugs from `Fixes:` tags ✅
4. Git tools with a time fence (the agent can't see the future) ✅
5. Baseline: a simple non-AI guesser ✅
6. Eval runner: the scoreboard
7. Agent v1
8. Run tracing
9. Improve with data: error analysis, v2 and v3
10. Final test run and write-up

**Later phases:** mock engineering world, RAG knowledge service, dashboard, patch review agent,
release-notes agent, feedback loop, MCP server, model comparison, and deployment on k3s.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run pytest
uv run ruff check .
uv run mypy
uv run reg-hunt --help
```
