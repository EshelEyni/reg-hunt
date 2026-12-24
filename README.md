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

11. Backend services, RAG, and reliability ✅
12. Dashboard ✅

**Phase 3: ship it**

13. Docker Compose: every service in a container ✅
14. Kubernetes with k3s, and a deploy script for one AWS server ✅ (tested on local k3s; not yet
    deployed to AWS)
15. Demo video and final README with results

## The code

```
apps/                 what runs: three pods and the command line
  dashboard/          pod: the React site, served by nginx
  hunter/             pod: the hunt queue and its web API
  knowledge/          pod: the past-bugs search over HTTP (optional)
  cli/                the reg-hunt command (not a pod)
libs/                 shared code the apps import
  agents/             the agent loop, the local agent, baselines, git tools, traces
  data/               the kernel history and the bug cases
  evals/              the scoreboard and the fixed sample
  knowledge/          the past-bugs search (BM25) the claude-rag agent uses
  common/             settings, logs, calls between services
deploy/               compose.yaml, Kubernetes files, the AWS script
```

Each pod's folder has its own `Dockerfile`. Tests sit next to their code, in each `tests/` folder.
The folder path is the import path: `libs/agents/agent.py` is `libs.agents.agent`.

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

The eval uses a fixed sample, [`libs/evals/sample_v1.txt`](libs/evals/sample_v1.txt): 200 random dev cases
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

## The services

The app runs as two small HTTP services (FastAPI). Each one can run on its own, in Docker, or in
Kubernetes. Settings come from environment variables.

| Service | Port | What it does |
|---|---|---|
| knowledge | 8002 | Search over 1,929 past mlx5 bugs, over HTTP. Optional: nothing calls it now. |
| hunter | 8003 | Serves the 1,929 real cases, and runs a method on them in a job queue that grades the answers. |

**RAG: search over past bugs.** `libs/knowledge/search.py` ranks past fixes with BM25, a classic
keyword-ranking formula. It needs no model and no API calls, so it is free and fast. The
`claude-rag` method gives the agent one more tool, `search_past_bugs`, which reads the cases file
in the same process: no service has to be running, so the command line works on its own. The
search has the same time fence as the git tools: it only returns bugs fixed before the case's
starting point.

**Reliability.**

- Calls between services retry on network errors and server errors, with growing waits. A 4xx error
  is not retried, because the request itself is wrong.
- The Claude API client retries rate limits and server errors.
- If the past-bugs search fails, the agent gets an error message for that tool and goes on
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

A React and TypeScript web app (`apps/dashboard/`). It talks to the two services through one address.

- **Bug cases:** the 1,929 real cases, newest first. Filter by split or by words in the report.
  Open one to read the report, start a hunt, and see the real answer.
- **Hunts:** every job the hunter ran. Open one to see the agent's work step by step: each tool
  call with its input and output, and the tokens, time, and cost of each turn.
- **Scores:** every saved eval run, with top-1 and its 95% confidence range, and how each method
  did on the hunts started from the dashboard.

The top bar shows today's spending against the daily limit. A paid hunt needs a second click to
confirm, so a stray click never spends money.

To start both services and the dashboard at once, run this from the repo root:

```
npm run setup   # once: installs the Python and npm packages
npm run dev     # starts everything and opens http://localhost:5180; Ctrl+C stops it all
npm run stop    # kills whatever still holds ports 8002, 8003, or 5180
```

## Containers and Kubernetes

The same app runs in containers: one image per pod.

- `reg-hunt/hunter` (`apps/hunter/Dockerfile`) and `reg-hunt/knowledge`
  (`apps/knowledge/Dockerfile`): Python, the code, and git. They hold the same code and differ in
  the server they start. They run as a normal user, not root.
- `reg-hunt/dashboard` (`apps/dashboard/Dockerfile`): the built React files, served by nginx. nginx
  also forwards `/api/hunter` to the hunter service, as Vite does in development.

**Where the images live.** After the checks pass on `main`, CI builds the three images for both
amd64 and arm64 and publishes them to GitHub's registry: `ghcr.io/esheleyni/reg-hunt-hunter`,
`-knowledge` and `-dashboard`, each tagged `latest` and with the commit id. A server pulls them from
there. On a Mac, `npm run docker:build` builds local copies instead (`reg-hunt/<app>:local`), and
the Colima overlay uses those.

No data or secrets go into an image. The kernel clone, the dataset, the hunts database, and the
eval runs are mounted from outside. The API key comes from `.env` or a Kubernetes secret.

**Docker Compose** (needs Docker Desktop):

```
npm run docker:up     # builds and starts everything: http://localhost:8080
npm run docker:logs   # follow the JSON logs of all three containers
npm run docker:down   # stops it
```

**Kubernetes with k3s** (`deploy/k8s/`): one Deployment and Service per part, health checks,
memory limits, and an Ingress that sends port 80 to the dashboard. The hunter keeps exactly one
copy, because its queue lives in one SQLite file. `kernel-fetch-job.yaml` clones the kernel
history on a new server.

**On a Mac, with Colima** (a small Linux VM that runs k3s):

```
brew install colima docker docker-compose kubectl
colima start --cpu 4 --memory 6 --kubernetes --k3s-arg=--write-kubeconfig-mode=644 --mount "$PWD:w"
colima ssh -- sudo sh -c "mkdir -p /srv && ln -sfn '$PWD' /srv/reg-hunt"   # after each colima start
npm run docker:build  # the 3 images; Colima's k3s sees them directly
npm run k8s:up        # kubectl apply -k deploy/k8s-colima: create or update everything
npm run k8s:status    # pods, services and ingress in the reg-hunt namespace
npm run k8s:down      # remove it all
```

The app is then at http://localhost. `deploy/k8s-colima` is `deploy/k8s` plus one Service, `ollama`,
that points to Ollama on the Mac (`host.lima.internal`), so the `local` method works from inside
the cluster with the Mac's GPU. The hunter reads the address from `LOCAL_MODEL_URL`; no machine
address is written in the code or the base files. On a GPU cluster, the overlay would run Ollama
in a pod instead.

**One AWS server** (`deploy/aws/deploy.sh`): installs k3s on an Ubuntu server, copies the dataset,
applies the Kubernetes files, and clones the kernel there. The server pulls the images from
ghcr.io, so push to `main` and let CI finish first. Running it again updates the app.

```
deploy/aws/deploy.sh ubuntu@<server-ip> path/to/key.pem
SEND_API_KEY=1 deploy/aws/deploy.sh ubuntu@<server-ip> path/to/key.pem   # also allow paid hunts
```

The server needs an x86_64 or arm64 CPU, 4 GB of RAM (for example t3.medium), a 30 GB disk, and ports 22
and 80 open to your own IP only. Keep port 80 closed to the world if you send the API key: anyone
who can open the page can start paid hunts, up to the daily budget.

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
npm run hunter                                     # http://localhost:8003/docs
cd apps/dashboard && npm install && npm run dev    # http://localhost:5180
```

## A local model

The `local` method runs the same agent on a model served by [Ollama](https://ollama.com), on your
own machine. Ollama accepts Anthropic's message format, so only the client and the request change.
The request leaves out what only Anthropic's server supports (betas, fallbacks, prompt caching) and
the effort setting. Local tokens cost nothing, and tool output is cut to 8,000 characters to fit a
smaller context.

```
ollama pull gemma4:e4b
OLLAMA_CONTEXT_LENGTH=32768 ollama serve           # the agent reads long diffs
uv run reg-hunt predict <case-id> --method local --save-trace local-trace.json
uv run reg-hunt eval run --method local --name local-gemma4-e4b-v1 --split dev --limit 10
```

Settings come from environment variables: `LOCAL_MODEL` (default `gemma4:e4b`), `LOCAL_MODEL_URL`
(default `http://localhost:11434`), `LOCAL_MAX_TOOL_CHARS` (default 8000), and `LOCAL_CONTEXT_TOKENS`
(default 32768, the same as `OLLAMA_CONTEXT_LENGTH`). When the conversation fills three quarters of
the context, the agent is told to submit. Put the model name in the run name, so results from
different models do not mix. `eval run` uses one worker for the local method: one local model
answers one request at a time. Local hunts cost nothing, so the hunter's daily budget does not stop
them.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run pytest
uv run ruff check .
uv run mypy
uv run reg-hunt --help
```
