"""reg-hunt dataset build | show: turn the kernel history into bug cases, and look at them."""

import random
from argparse import Namespace
from collections import Counter
from datetime import UTC, datetime, time

from libs.data.dataset import DropReason, build_cases, load_cases, save_cases


def build(args: Namespace) -> int:
    """Turn every mlx5 fix into a case, save them, and say how many were dropped and why."""
    cutoff = datetime.combine(args.cutoff, time(), tzinfo=UTC)
    print("Building cases from the mlx5 history...")
    result = build_cases(args.repo, test_cutoff=cutoff)
    save_cases(result.cases, args.path)
    print(f"\nFix commits found:  {result.candidates:,}")
    for reason in DropReason:
        print(f"  dropped: {reason.value:<40} {result.funnel[reason]:>5,}")
    print(f"  kept:    {'':<40} {result.funnel['kept']:>5,}")
    splits = Counter(case.split for case in result.cases)
    print(f"\nSplit (cutoff {cutoff:%Y-%m-%d}): dev {splits['dev']:,}, test {splits['test']:,}")
    print(f"Saved to {args.path}")
    return 0


def show(args: Namespace) -> int:
    """Print a few random cases with their answers, to see what the quiz looks like."""
    cases = [
        case for case in load_cases(args.path) if args.split is None or case.split == args.split
    ]
    for case in random.Random(args.seed).sample(cases, min(args.n, len(cases))):
        print("=" * 80)
        print(f"Case {case.id} [{case.split}]  fix landed {case.fix_date:%Y-%m-%d}")
        print("-" * 80)
        print(case.bug_report)
        print("-" * 80)
        print(f"ANSWER: {case.culprit_sha[:12]} {case.culprit_subject}")
        print(
            f"        landed {case.culprit_date:%Y-%m-%d}, "
            f"{case.mlx5_commits_between} mlx5 commits before the fix"
        )
    return 0
