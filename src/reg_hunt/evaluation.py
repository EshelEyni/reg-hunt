"""The scoreboard: run a method on a fixed sample of cases and score it.

Results are broken down by split (dev / test) and by difficulty, because test cases are
much harder than dev cases. Without the breakdown, a drop in score could mean a worse
method or just harder cases.
"""

import json
import math
import random
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from reg_hunt.dataset import Case
from reg_hunt.prediction import Method, Prediction, answer_rank
from reg_hunt.tools import GitTools
from reg_hunt.trace import save_trace, trace_path

DEFAULT_SAMPLE_PATH = Path("evals/sample_v1.txt")
DEFAULT_RUNS_DIR = Path("runs")
DEV_SAMPLE_SIZE = 200
TOP_KS = (1, 3, 10)

# How far back the culprit is, in mlx5 commits between it and the fix.
BUCKETS: tuple[tuple[str, float], ...] = (("near", 100), ("mid", 1000), ("far", math.inf))


def difficulty(case: Case) -> str:
    for name, upper in BUCKETS:
        if case.mlx5_commits_between <= upper:
            return name
    raise AssertionError("unreachable")


# -- The fixed sample -----------------------------------------------------------


def make_sample(cases: Sequence[Case], dev_size: int = DEV_SAMPLE_SIZE, seed: int = 1) -> list[str]:
    """Pick a random set of dev cases plus every test case. Returns case ids, shuffled."""
    dev = sorted(case.id for case in cases if case.split == "dev")
    test = sorted(case.id for case in cases if case.split == "test")
    rng = random.Random(seed)
    picked = rng.sample(dev, min(dev_size, len(dev))) + test
    rng.shuffle(picked)
    return picked


def save_sample(ids: Sequence[str], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{case_id}\n" for case_id in ids), encoding="utf-8")


def load_sample(path: Path, cases: Sequence[Case]) -> list[Case]:
    """The cases named in a sample file, in the file's order."""
    by_id = {case.id: case for case in cases}
    ids = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    missing = [case_id for case_id in ids if case_id not in by_id]
    if missing:
        raise ValueError(f"{len(missing)} sample cases are not in the dataset, e.g. {missing[0]}.")
    return [by_id[case_id] for case_id in ids]


# -- Running and scoring ----------------------------------------------------------


class ScoredPrediction(BaseModel):
    prediction: Prediction
    split: str
    difficulty: str
    rank: int | None  # Position of the culprit among the suspects, 1-based.
    invalid_suspects: int  # Suspects that do not exist or come after the starting point.


def score(case: Case, prediction: Prediction, tools: GitTools) -> ScoredPrediction:
    return ScoredPrediction(
        prediction=prediction,
        split=case.split,
        difficulty=difficulty(case),
        rank=answer_rank(prediction.suspects, case.culprit_sha),
        invalid_suspects=sum(not tools.is_visible_commit(s) for s in prediction.suspects),
    )


def run_eval(
    method: Method,
    cases: Sequence[Case],
    repo: Path,
    run_dir: Path,
    workers: int = 8,
    on_result: Callable[[ScoredPrediction, int, int], None] | None = None,
    budget_usd: float | None = None,
) -> list[ScoredPrediction]:
    """Run a method on every case and save each result as soon as it is ready.

    Agents that keep a trace get it saved to `traces/<case_id>.json` in the run folder.
    Cases already in the run's results file are skipped, so a stopped run can resume.
    With a budget, no new case starts once the run's total cost (including earlier,
    resumed results) reaches it. Cases already running still finish, so the total can
    go over by up to `workers` cases. Skipped cases are not saved, so a later run with a
    bigger budget picks them up.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    results_path = run_dir / "predictions.jsonl"
    done = load_results(run_dir)
    done_ids = {result.prediction.case_id for result in done}
    todo = [case for case in cases if case.id not in done_ids]
    (run_dir / "meta.json").write_text(
        json.dumps({"method": method.name, "cases": len(cases)}, indent=2), encoding="utf-8"
    )

    # A one-item list, so the worker threads can update the shared total.
    spent = [sum(result.prediction.cost_usd for result in done)]
    spent_lock = threading.Lock()

    def one(case: Case) -> ScoredPrediction | None:
        with spent_lock:
            if budget_usd is not None and spent[0] >= budget_usd:
                return None
        tools = GitTools(repo=repo, base_sha=case.base_sha)
        start = time.perf_counter()
        try:
            prediction = method.predict(case, tools)
        except Exception as error:  # A crash in one case must not stop the run.
            prediction = Prediction(
                case_id=case.id,
                method=method.name,
                error=f"{type(error).__name__}: {error}",
                seconds=time.perf_counter() - start,
            )
        if prediction.trace is not None:
            save_trace(prediction.trace, trace_path(run_dir, case.id))
        # Count the cost here, in the worker, so the next case's budget check sees it.
        with spent_lock:
            spent[0] += prediction.cost_usd
        return score(case, prediction, tools)

    results = list(done)
    with (
        ThreadPoolExecutor(max_workers=workers) as pool,
        results_path.open("a", encoding="utf-8") as out,
    ):
        futures = [pool.submit(one, case) for case in todo]
        for future in as_completed(futures):
            result = future.result()
            if result is None:
                continue  # Skipped: the budget was used up.
            out.write(result.model_dump_json() + "\n")
            out.flush()
            results.append(result)
            if on_result:
                on_result(result, len(results), len(cases))
    return results


def load_results(run_dir: Path) -> list[ScoredPrediction]:
    path = run_dir / "predictions.jsonl"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as file:
        return [ScoredPrediction.model_validate_json(line) for line in file if line.strip()]


# -- Summaries ------------------------------------------------------------------


@dataclass
class GroupStats:
    n: int
    top_k: dict[int, int]  # k -> number of cases with the culprit in the top k
    invalid_suspects: int
    total_suspects: int
    errors: int
    seconds: float
    cost_usd: float
    tool_calls: int

    def rate(self, k: int) -> float:
        return self.top_k[k] / self.n if self.n else 0.0


def summarize(results: Iterable[ScoredPrediction]) -> dict[tuple[str, str], GroupStats]:
    """Stats per (split, difficulty), plus ("all", ...) and (..., "all") totals."""
    groups: dict[tuple[str, str], list[ScoredPrediction]] = defaultdict(list)
    for result in results:
        for split in (result.split, "all"):
            for bucket in (result.difficulty, "all"):
                groups[(split, bucket)].append(result)
    return {key: _stats(members) for key, members in groups.items()}


def _stats(results: Sequence[ScoredPrediction]) -> GroupStats:
    return GroupStats(
        n=len(results),
        top_k={k: sum(r.rank is not None and r.rank <= k for r in results) for k in TOP_KS},
        invalid_suspects=sum(r.invalid_suspects for r in results),
        total_suspects=sum(len(r.prediction.suspects) for r in results),
        errors=sum(r.prediction.error is not None for r in results),
        seconds=sum(r.prediction.seconds for r in results),
        cost_usd=sum(r.prediction.cost_usd for r in results),
        tool_calls=sum(r.prediction.tool_calls for r in results),
    )


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval for a success rate. Honest even for small samples."""
    if n == 0:
        return (0.0, 0.0)
    p = successes / n
    denominator = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return (max(0.0, center - half), min(1.0, center + half))


def format_report(name: str, results: Sequence[ScoredPrediction]) -> str:
    stats = summarize(results)
    lines = [
        f"Run: {name}   ({len(results)} cases)",
        "",
        f"{'split':<6}{'difficulty':<12}{'n':>5}  {'top-1':>7} {'95% CI':>13}  {'top-3':>6}"
        f"  {'top-10':>6}  {'invalid':>7}  {'errors':>6}  {'s/case':>6}  {'$/case':>7}",
    ]
    for split in ("dev", "test", "world", "all"):
        for bucket in (*(name for name, _ in BUCKETS), "all"):
            group = stats.get((split, bucket))
            if group is None:
                continue
            low, high = wilson_interval(group.top_k[1], group.n)
            invalid = group.invalid_suspects / group.total_suspects if group.total_suspects else 0
            lines.append(
                f"{split:<6}{bucket:<12}{group.n:>5}  {group.rate(1):>7.1%}"
                f" {f'{low:.0%}-{high:.0%}':>13}  {group.rate(3):>6.1%}  {group.rate(10):>6.1%}"
                f"  {invalid:>7.1%}  {group.errors:>6}  {group.seconds / group.n:>6.1f}"
                f"  {group.cost_usd / group.n:>7.3f}"
            )
        lines.append("")
    return "\n".join(lines).rstrip()


def format_compare(
    name_a: str,
    results_a: Sequence[ScoredPrediction],
    name_b: str,
    results_b: Sequence[ScoredPrediction],
) -> str:
    """Which cases each run got right at rank 1 that the other did not."""
    a = {r.prediction.case_id: r for r in results_a}
    b = {r.prediction.case_id: r for r in results_b}
    common = sorted(a.keys() & b.keys())
    lines = [f"Comparing {name_a} (A) with {name_b} (B) on {len(common)} shared cases", ""]
    lines.append(
        f"{'split':<6}{'A top-1':>9}{'B top-1':>9}{'both':>7}"
        f"{'A only':>8}{'B only':>8}{'neither':>9}"
    )
    for split in ("dev", "test", "world", "all"):
        ids = [i for i in common if split == "all" or a[i].split == split]
        if not ids:
            continue
        a_hit = {i for i in ids if a[i].rank == 1}
        b_hit = {i for i in ids if b[i].rank == 1}
        lines.append(
            f"{split:<6}{len(a_hit) / len(ids):>9.1%}{len(b_hit) / len(ids):>9.1%}"
            f"{len(a_hit & b_hit):>7}{len(a_hit - b_hit):>8}{len(b_hit - a_hit):>8}"
            f"{len(ids) - len(a_hit | b_hit):>9}"
        )
    a_only = sorted(i for i in common if a[i].rank == 1 and b[i].rank != 1)
    b_only = sorted(i for i in common if b[i].rank == 1 and a[i].rank != 1)
    lines += [
        "",
        f"Only A at rank 1: {' '.join(a_only) or '-'}",
        f"Only B at rank 1: {' '.join(b_only) or '-'}",
    ]
    return "\n".join(lines)
