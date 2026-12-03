"""Scores for the dashboard: saved eval runs, and live hunts by method."""

import json
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel

from reg_hunt.evaluation import load_results, summarize, wilson_interval
from reg_hunt.services.hunter import Hunt, HuntStatus


class SplitScore(BaseModel):
    n: int
    top1: float
    top1_low: float  # 95% confidence interval for top-1.
    top1_high: float
    top3: float
    top10: float
    errors: int
    seconds_per_case: float
    cost_per_case: float


class EvalRun(BaseModel):
    name: str
    method: str
    splits: dict[str, SplitScore]  # "dev", "test", "world", "all"


def eval_runs(runs_dir: Path) -> list[EvalRun]:
    """Every saved eval run, with its scores per split."""
    runs = []
    for run_dir in sorted(p for p in runs_dir.glob("*") if (p / "predictions.jsonl").exists()):
        results = load_results(run_dir)
        if not results:
            continue
        meta_path = run_dir / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        splits = {}
        for (split, bucket), stats in summarize(results).items():
            if bucket != "all":
                continue
            low, high = wilson_interval(stats.top_k[1], stats.n)
            splits[split] = SplitScore(
                n=stats.n,
                top1=stats.rate(1),
                top1_low=low,
                top1_high=high,
                top3=stats.rate(3),
                top10=stats.rate(10),
                errors=stats.errors,
                seconds_per_case=stats.seconds / stats.n,
                cost_per_case=stats.cost_usd / stats.n,
            )
        runs.append(EvalRun(name=run_dir.name, method=str(meta.get("method", "?")), splits=splits))
    return runs


class MethodScore(BaseModel):
    method: str
    hunts: int  # Finished hunts with a known answer.
    top1: int
    top3: int
    unscored: int  # Finished hunts on hand-filed reports: nobody knows the answer.
    cost_usd: float


def live_scores(hunts: Iterable[Hunt]) -> list[MethodScore]:
    """How each method did on the hunts the hunter has run so far."""
    groups: dict[str, list[Hunt]] = defaultdict(list)
    for hunt in hunts:
        if hunt.status is HuntStatus.DONE:
            groups[hunt.method].append(hunt)
    scores = []
    for method, done in sorted(groups.items()):
        known = [h for h in done if not h.case_id.startswith("report-")]
        scores.append(
            MethodScore(
                method=method,
                hunts=len(known),
                top1=sum(h.rank == 1 for h in known),
                top3=sum(h.rank is not None and h.rank <= 3 for h in known),
                unscored=len(done) - len(known),
                cost_usd=round(sum(h.cost_usd for h in done), 4),
            )
        )
    return scores
