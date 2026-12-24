"""reg-hunt eval sample | run | report | compare: the scoreboard."""

from argparse import Namespace

from libs.agents.methods import METHODS
from libs.data.dataset import load_cases
from libs.evals.evaluation import (
    ScoredPrediction,
    format_compare,
    format_report,
    load_results,
    load_sample,
    make_sample,
    run_eval,
    save_sample,
)


def sample(args: Namespace) -> int:
    """Pick the fixed list of cases every method is scored on, and save it."""
    if args.out.exists() and not args.force:
        print(f"{args.out} already exists. Scores are only comparable on the same sample.")
        print("Pass --force to replace it anyway, or choose another --out.")
        return 1
    ids = make_sample(load_cases(args.path), dev_size=args.dev_size, seed=args.seed)
    save_sample(ids, args.out)
    print(f"Saved {len(ids)} case ids to {args.out}.")
    return 0


def run(args: Namespace) -> int:
    """Run one method on many cases in parallel, then print the report and the cost."""
    all_cases = load_cases(args.path)
    cases = all_cases if args.all_cases else load_sample(args.sample, all_cases)
    if args.split:
        cases = [case for case in cases if case.split == args.split]
    if args.limit:
        cases = cases[: args.limit]
    run_dir = args.runs_dir / args.name

    def progress(result: ScoredPrediction, done: int, total: int) -> None:
        mark = "error" if result.prediction.error else f"rank {result.rank or '-'}"
        print(f"  [{done:>4}/{total}] {result.prediction.case_id} {mark}", flush=True)

    print(f"Running {args.method} on {len(cases)} cases -> {run_dir}")
    results = run_eval(
        METHODS[args.method](),
        cases,
        args.repo,
        run_dir,
        workers=args.workers or (1 if args.method == "local" else 8),
        on_result=progress,
        budget_usd=args.budget,
    )
    ids = {case.id for case in cases}
    print()
    scored = [r for r in results if r.prediction.case_id in ids]
    print(format_report(args.name, scored))
    total = sum(r.prediction.cost_usd for r in scored)
    print()
    print(f"Total cost: ${total:.2f} for {len(scored)} of {len(cases)} cases.")
    return 0


def report(args: Namespace) -> int:
    """Print the scores of one saved run."""
    print(format_report(args.name, load_results(args.runs_dir / args.name)))
    return 0


def compare(args: Namespace) -> int:
    """Show which cases each of two runs got right that the other did not."""
    a = load_results(args.runs_dir / args.name_a)
    b = load_results(args.runs_dir / args.name_b)
    print(format_compare(args.name_a, a, args.name_b, b))
    return 0
