"""Scores for the dashboard: saved eval runs, and live hunts by method."""

import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from apps.hunter.queue import Hunt, HuntStatus
from libs.evals.evaluation import load_results, summarize, wilson_interval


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
    splits: dict[str, SplitScore]  # "dev", "test", "all"
    updated_at: datetime  # When the run last saved a result.


def eval_runs(runs_dir: Path) -> list[EvalRun]:
    """Every saved eval run, with its scores per split. Newest first."""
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
        updated_at = datetime.fromtimestamp((run_dir / "predictions.jsonl").stat().st_mtime, UTC)
        method = str(meta.get("method", "?"))
        runs.append(EvalRun(name=run_dir.name, method=method, splits=splits, updated_at=updated_at))
    return sorted(runs, key=lambda run: run.updated_at, reverse=True)


class MethodScore(BaseModel):
    method: str
    hunts: int  # Finished hunts.
    top1: int
    top3: int
    cost_usd: float
    last_hunt_at: datetime  # When the method's latest finished hunt started.


def live_scores(hunts: Iterable[Hunt]) -> list[MethodScore]:
    """How each method did on the hunts the hunter has run so far. Most recently used first."""
    groups: dict[str, list[Hunt]] = defaultdict(list)
    for hunt in hunts:
        if hunt.status is HuntStatus.DONE:
            groups[hunt.method].append(hunt)
    scores = []
    for method, done in sorted(groups.items()):
        scores.append(
            MethodScore(
                method=method,
                hunts=len(done),
                top1=sum(h.rank == 1 for h in done),
                top3=sum(h.rank is not None and h.rank <= 3 for h in done),
                cost_usd=round(sum(h.cost_usd for h in done), 4),
                last_hunt_at=max(h.started_at or h.created_at for h in done),
            )
        )
    return sorted(scores, key=lambda score: score.last_hunt_at, reverse=True)
