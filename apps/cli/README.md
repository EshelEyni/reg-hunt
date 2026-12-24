# The `reg-hunt` command

Run every command from the repo root, through uv:

```bash
uv run reg-hunt <command> <action> [options]
```

Add `--help` anywhere to see the options, e.g. `uv run reg-hunt eval run --help`.
No service has to be running: the CLI calls `libs/` directly.

**The usual order:**
`kernel fetch` → `dataset build` → `predict` (one case) → `eval run` (many) → `trace` (why).

**Methods** (for `--method`): `recency`, `keyword` (free, non-AI baselines), `claude`,
`claude-rag` (paid, need `ANTHROPIC_API_KEY` in `.env`), `local` (free, needs Ollama running).

---

## kernel: the Linux kernel repository

### `reg-hunt kernel fetch`
Clones the Linux kernel and checks out only the two mlx5 folders. The first run downloads
1–2 GB. Running it again is safe: an existing clone is reused, not downloaded again.

| Option | Default | Meaning |
|---|---|---|
| `--repo PATH` | `data/linux` | Where the clone goes. |

### `reg-hunt kernel stats`
Prints numbers about the mlx5 history: how many commits, how many have a `Fixes:` line,
fixes per year, and the 3 latest fixes with the commits they fix.

| Option | Default | Meaning |
|---|---|---|
| `--repo PATH` | `data/linux` | The kernel clone to read. |

---

## dataset: the bug cases (the quiz)

### `reg-hunt dataset build`
Turns every mlx5 fix commit into a test case: the bug report is the fix's message with the
answer removed, and the hidden answer is the commit its `Fixes:` line names. Prints how many
fixes it kept, and why it dropped the others. Writes one case per line (JSON).

| Option | Default | Meaning |
|---|---|---|
| `--repo PATH` | `data/linux` | The kernel clone to read. |
| `--path PATH` | `data/dataset/mlx5_cases.jsonl` | Where to save the cases. |
| `--cutoff YYYY-MM-DD` | `2026-07-01` | Fixes on or after this date go to the `test` split (newer than the model's training data); older ones go to `dev`. |

### `reg-hunt dataset show`
Prints a few random cases with their answers, to see what the quiz looks like.

| Option | Default | Meaning |
|---|---|---|
| `--path PATH` | `data/dataset/mlx5_cases.jsonl` | The cases file. |
| `--split dev\|test` | both | Only show this split. |
| `-n N` | `5` | How many cases. |
| `--seed N` | `0` | Random seed: the same seed shows the same cases. |

---

## predict: one method on one case

### `reg-hunt predict <case-id>`
Runs one method on one case and prints its reasoning, its suspects (most likely first), and
where the real culprit landed in that list. The best way to watch one hunt.

| Argument / option | Default | Meaning |
|---|---|---|
| `case-id` | (required) | The case id: the first 12 characters of the fix commit. |
| `--method NAME` | `keyword` | Which method hunts. |
| `--save-trace FILE` | none | Save the agent's full step-by-step record to this file (agent methods only). |
| `--repo PATH` | `data/linux` | The kernel clone. |
| `--path PATH` | `data/dataset/mlx5_cases.jsonl` | The cases file. |

Example: `uv run reg-hunt predict cfbc3608a8c6 --method local`

---

## eval: the scoreboard

### `reg-hunt eval sample`
Picks the fixed list of cases every method is scored on, and saves their ids: 200 random dev
cases plus every test case. Scores are only comparable on the same list, so it refuses to
overwrite an existing one.

| Option | Default | Meaning |
|---|---|---|
| `--path PATH` | `data/dataset/mlx5_cases.jsonl` | The cases file. |
| `--out FILE` | `libs/evals/sample_v1.txt` | Where to save the list. |
| `--dev-size N` | `200` | How many dev cases. |
| `--seed N` | `1` | Random seed. |
| `--force` | off | Overwrite an existing list anyway. |

### `reg-hunt eval run`
Runs one method on the sample, several cases at a time. Saves each result as soon as it is
ready, in `runs/<name>/`, so a stopped run picks up where it left off. At the end, prints the
report and the total cost.

| Option | Default | Meaning |
|---|---|---|
| `--method NAME` | (required) | Which method hunts. |
| `--name NAME` | (required) | The run's name, e.g. `claude-v1`. Also its folder under `runs/`. |
| `--sample FILE` | `libs/evals/sample_v1.txt` | Which list of cases to run. |
| `--all-cases` | off | Run every case in the cases file, not the sample. |
| `--split dev\|test` | both | Only run this split. |
| `--limit N` | all | Only the first N cases. Good for a cheap try. |
| `--workers N` | 8 (1 for `local`) | Cases at a time. |
| `--budget DOLLARS` | none | Stop starting new cases once the run has cost this much. |
| `--runs-dir PATH` | `runs` | Where runs are saved. |
| `--repo PATH` | `data/linux` | The kernel clone. |
| `--path PATH` | `data/dataset/mlx5_cases.jsonl` | The cases file. |

Example: `uv run reg-hunt eval run --method claude --name claude-v1 --limit 10 --budget 1.50`

### `reg-hunt eval report <name>`
Prints the scores of a saved run: top-1 (with its 95% confidence range), top-3 and top-10,
per split and per difficulty (near / mid / far: how far back the culprit is), plus invalid
suspects, errors, seconds and dollars per case.

| Argument / option | Default | Meaning |
|---|---|---|
| `name` | (required) | The run's name. |
| `--runs-dir PATH` | `runs` | Where runs are saved. |

### `reg-hunt eval compare <name-a> <name-b>`
Compares two runs case by case: which cases each one got right at rank 1 and the other did not.

| Argument / option | Default | Meaning |
|---|---|---|
| `name-a`, `name-b` | (required) | The two runs' names. |
| `--runs-dir PATH` | `runs` | Where runs are saved. |

---

## trace: why the agent answered what it did

### `reg-hunt trace <name> <case-id>`
Prints the agent's step-by-step record for one case of a saved run: each turn, its thinking,
every tool call with its input and output, and the tokens, time and cost of each turn.

| Argument / option | Default | Meaning |
|---|---|---|
| `name` | (required) | The run's name. |
| `case-id` | (required) | The case. |
| `--lines N` | `15` | How many lines of each tool output to show. |
| `--prompt` | off | Also print the system prompt. |
| `--runs-dir PATH` | `runs` | Where runs are saved. |

---

## Where the code is

| File | What it holds |
|---|---|
| [main.py](main.py) | `main()`: loads `.env`, parses, runs the chosen command. |
| [parser.py](parser.py) | Every command and option above, and which function runs each. |
| [commands/](commands/) | One file per section above: `kernel.py`, `dataset.py`, `predict.py`, `evals.py`, `trace.py`. |
