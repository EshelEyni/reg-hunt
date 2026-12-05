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
6. Eval runner: the scoreboard ✅
7. Agent v1 ✅
8. Run tracing ✅
9. Improve with data: error analysis, v2 and v3
10. Final test run and write-up

**Phase 2: a running app**

11. Mock world: a fake team that plants bugs, a mock CI, and bug reports ✅
12. Backend services, RAG, and reliability ✅
13. Dashboard ✅

**Later phases:** patch review agent, release-notes agent, feedback loop, MCP server, model
comparison, and deployment on k3s.

## The dataset

Every mlx5 fix commit with exactly one `Fixes:` line becomes a test case:

- **Bug report:** the fix commit's message, with trailers (`Fixes:`, `Signed-off-by:`, and so on)
  removed and commit hashes replaced by `<commit>`.
- **Starting point:** the parent of the fix. The agent sees the repository only as of this commit.
- **Hidden answer:** the commit named in `Fixes:`.

| Step | Cases |
|---|---|
| mlx5 fix commits with a `Fixes:` line | 2,134 |
| dropped: more than one `Fixes:` line | 87 |
| dropped: culprit sha unknown or ambiguous | 18 |
| dropped: culprit not in the fix's history | 1 |
| dropped: culprit does not touch mlx5 | 56 |
| dropped: bug report names the culprit | 43 |
| **kept** | **1,929** |

Fixes that landed on or after 2026-07-01 form the **test split** (96 cases). That date is after the
model's training data, so the model cannot have seen these bugs. Older fixes form the **dev split**.

The eval uses a fixed sample, [`evals/sample_v1.txt`](evals/sample_v1.txt): 200 random dev cases
and all 96 test cases. Scores are broken down by **difficulty**, which is how many mlx5 commits sit
between the culprit and the fix: near (up to 100), mid (101 to 1,000), and far (over 1,000).

## Results

Top-1 means the culprit is the first suspect. The range is a 95% confidence interval.

| Method | dev top-1 | dev top-3 | test top-1 | test top-3 | s/case |
|---|---|---|---|---|---|
| Recency (latest 10 commits) | 0.0% (0-2%) | 0.0% | 0.0% (0-4%) | 0.0% | 0.3 |
| Keyword (search code names from the report) | 31.0% (25-38%) | 38.0% | 40.6% (31-51%) | 54.2% | 20 |
| Claude agent v1 (Opus 5.5), first 10 dev cases only | 100% (72-100%) | 100% | not run yet | | 23 |

**Dev and test differ in two opposite ways.** Test culprits are further back (median 1,749 mlx5
commits before the fix, against 379 for dev), which should make them harder. But test bug reports are
richer: a median of 118 words and 6 code names, against 56 words and 1 code name for dev. The
keyword baseline depends on code names, so it scores higher on test. Compare methods within a split,
and look at the difficulty breakdown, not only the totals.

**The agent's first run is small on purpose.** It ran on 10 dev cases for $0.45 in total ($0.045 per
case). It ranked the culprit first in all 10. The keyword baseline got none of these 10 right. Ten cases
give a wide confidence interval, so this is a first signal, not a result. Dev cases are also from
before the model's training cutoff, so the model may remember some of these fixes. Only the test split
(after the cutoff) gives an honest score. The full runs come in steps 9 and 10.

## The mock world

Real cases run out, and the model may have seen old ones in training. The mock world makes new
ones without limit.

- **A fake team** makes commits on a side branch of the real kernel clone, on top of the real
  history. Most commits are harmless: they add a comment to a function.
- **Some commits plant a bug.** Each bug is a classic driver mistake in a real mlx5 function: a loop
  that reads one item too far, a removed error check, a missing free, or a missing unlock. The
  commit title reads like a normal cleanup, and harmless commits use the same kinds of titles.
- **Traps.** Sometimes a harmless commit lands in the same function right after a bug. Then the
  newest change to the function is not the culprit.
- **A mock CI** runs once per tick. It catches each bug 2 to 10 commits after it landed, like real
  tests that catch a bug days later.
- **A mock engineer** files a bug report with a kernel log (KASAN, kmemleak, a hung task, or a NULL
  pointer crash). The log names the function, but not the commit.

Each report becomes a normal case with the split `world`, so the agent and the eval run on it
unchanged. The keyword baseline scores 0% on 17 world cases. The bugs change one line inside a
function, so searching for the function's name does not find them.

The Claude agent found the culprit first in 3 of 3 world cases, for $0.41 in total. In all three,
it took the same four steps: find the function, read it, run blame on the broken lines, and read
the suspect commit. One case had a trap commit in the same function, but the trap never came into
play: blame on the broken lines did not show it. These cases may be too easy: the log names the exact function that holds the bug. A harder world could put the
bug in a helper that the named function calls.

## The services

The app runs as three small HTTP services (FastAPI). Each one can run on its own, in Docker, or in
Kubernetes. Settings come from environment variables.

| Service | Port | What it does |
|---|---|---|
| world | 8001 | The mock world over HTTP: tick it, plant a bug, read commits, CI runs, and cases. |
| knowledge | 8002 | Search over 1,929 past mlx5 bugs, for the agent (RAG). |
| hunter | 8003 | A job queue that runs a method on cases and grades the answers. |

**RAG: search over past bugs.** The knowledge service ranks past fixes with BM25, a classic
keyword-ranking formula. It needs no model and no API calls, so it is free and runs on a small
server. The `claude-rag` method gives the agent one more tool, `search_past_bugs`. The search has
the same time fence as the git tools: it only returns bugs fixed before the case's starting point.

**Reliability.**

- Calls between services retry on network errors and server errors, with growing waits. A 4xx error
  is not retried, because the request itself is wrong.
- The Claude API client retries rate limits and server errors.
- If the knowledge service is down, the agent gets an error message for that tool and goes on
  without it.
- Hunts live in SQLite, so they survive a restart. A hunt that was running when the service stopped
  goes back to the queue.
- A crashed hunt is retried once. A finished answer is never retried, even a wrong one.
- **A daily spending limit** (`HUNT_DAILY_BUDGET_USD`, default $1.00). Over the limit, the hunter
  refuses new hunts and skips queued ones. Nothing calls Claude on its own: a hunt starts only when
  someone asks for it.
- Every request gets an id, which is passed from service to service. Logs are JSON lines, one per
  event, with that id.

## The dashboard

A React and TypeScript web app (`dashboard/`). It talks to the three services through one address.

- **World:** the world's numbers, buttons to move time forward or plant a bug, the recent commits
  (with planted bugs marked), and the nightly CI runs.
- **Inbox:** every bug report. Open one to read it, start a hunt, and see the planted answer.
- **Hunts:** every job the hunter ran. Open one to see the agent's work step by step: each tool
  call with its input and output, and the tokens, time, and cost of each turn.
- **Scores:** every saved eval run, with top-1 and its 95% confidence range, and how each method
  did on the hunts started from the dashboard.
- **Ask:** search the past bugs (free), or file your own bug report and hunt it.

The top bar shows today's spending against the daily limit. A paid hunt needs a second click to
confirm, so a stray click never spends money.

To start the three services and the dashboard at once, run this from the repo root:

```
npm run setup   # once: installs the Python and npm packages
npm run dev     # starts everything and opens http://localhost:5180; Ctrl+C stops it all
npm run stop    # kills whatever still holds ports 8001, 8002, 8003, or 5180
```

## Usage

```
uv run reg-hunt kernel fetch                       # clone the kernel (about 2.5 GB)
uv run reg-hunt dataset build                      # build the cases
uv run reg-hunt eval run --method keyword --name keyword-v1
uv run reg-hunt eval report keyword-v1
uv run reg-hunt eval compare keyword-v1 recency-v1
uv run reg-hunt predict <case-id> --method keyword # one case, step by step
uv run reg-hunt eval run --method claude --name claude-v1 --limit 10 --budget 1.50
uv run reg-hunt trace claude-v1 <case-id>          # every turn, tool call, and token
uv run reg-hunt world init                         # start a mock world on the newest kernel commit
uv run reg-hunt world tick -n 40                   # 40 days of commits and nightly CI runs
uv run reg-hunt world log                          # the world's commits, with the bugs marked
uv run reg-hunt eval run --method keyword --name world-keyword --path data/world/cases.jsonl --all-cases
uv run reg-hunt serve world                        # http://localhost:8001/docs
uv run reg-hunt serve knowledge                    # http://localhost:8002/docs
uv run reg-hunt serve hunter                       # http://localhost:8003/docs
cd dashboard && npm install && npm run dev         # http://localhost:5180
```

## Development

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run pytest
uv run ruff check .
uv run mypy
uv run reg-hunt --help
```
