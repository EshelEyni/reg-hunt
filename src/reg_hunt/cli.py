"""Command-line entry point for reg-hunt."""

import argparse
import random
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from pathlib import Path

from reg_hunt import __version__
from reg_hunt.dataset import (
    DEFAULT_DATASET_PATH,
    DEFAULT_TEST_CUTOFF,
    DropReason,
    build_cases,
    load_cases,
    save_cases,
)
from reg_hunt.git import GitError
from reg_hunt.kernel import (
    DEFAULT_KERNEL_DIR,
    Commit,
    fetch_kernel,
    history_stats,
    iter_commits,
)
from reg_hunt.methods import METHODS
from reg_hunt.prediction import answer_rank
from reg_hunt.tools import GitTools

SAMPLE_SIZE = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reg-hunt",
        description="Regression Hunter: an AI agent that finds which change broke the driver.",
    )
    parser.add_argument("--version", action="version", version=f"reg-hunt {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    kernel = commands.add_parser("kernel", help="Work with the Linux kernel repository.")
    kernel_commands = kernel.add_subparsers(dest="kernel_command", metavar="<action>")
    for name, help_text in [
        ("fetch", "Clone the kernel and check out the mlx5 driver folders."),
        ("stats", "Count mlx5 commits and Fixes: tags."),
    ]:
        sub = kernel_commands.add_parser(name, help=help_text)
        _add_repo_argument(sub)

    dataset = commands.add_parser("dataset", help="Build and inspect the test cases.")
    dataset_commands = dataset.add_subparsers(dest="dataset_command", metavar="<action>")
    build = dataset_commands.add_parser("build", help="Turn mlx5 Fixes: commits into cases.")
    _add_repo_argument(build)
    _add_dataset_argument(build)
    build.add_argument(
        "--cutoff",
        type=date.fromisoformat,
        default=DEFAULT_TEST_CUTOFF.date(),
        help="Fixes that landed on or after this date go to the test split "
        f"(default: {DEFAULT_TEST_CUTOFF.date()}).",
    )
    show = dataset_commands.add_parser("show", help="Print a few cases to review by eye.")
    _add_dataset_argument(show)
    show.add_argument("--split", choices=["dev", "test"], help="Only show this split.")
    show.add_argument("-n", type=int, default=5, help="How many cases to show (default: 5).")
    show.add_argument("--seed", type=int, default=0, help="Random seed for picking cases.")

    predict = commands.add_parser("predict", help="Run one method on one case.")
    predict.add_argument("case_id", help="The case id (the first 12 characters of the fix).")
    predict.add_argument("--method", choices=sorted(METHODS), default="keyword")
    _add_repo_argument(predict)
    _add_dataset_argument(predict)
    return parser


def _add_repo_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repo",
        type=Path,
        default=DEFAULT_KERNEL_DIR,
        help=f"Path to the kernel clone (default: {DEFAULT_KERNEL_DIR}).",
    )


def _add_dataset_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--path",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help=f"Path to the cases file (default: {DEFAULT_DATASET_PATH}).",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "kernel" and args.kernel_command == "fetch":
        return _kernel_fetch(args.repo)
    if args.command == "kernel" and args.kernel_command == "stats":
        return _kernel_stats(args.repo)
    if args.command == "dataset" and args.dataset_command == "build":
        cutoff = datetime.combine(args.cutoff, time(), tzinfo=UTC)
        return _dataset_build(args.repo, args.path, cutoff)
    if args.command == "dataset" and args.dataset_command == "show":
        return _dataset_show(args.path, args.split, args.n, args.seed)
    if args.command == "predict":
        return _predict(args.case_id, args.method, args.repo, args.path)
    parser.print_help()
    return 0


def _predict(case_id: str, method_name: str, repo: Path, path: Path) -> int:
    case = next((c for c in load_cases(path) if c.id == case_id), None)
    if case is None:
        print(f"No case with id {case_id} in {path}.")
        return 1
    method = METHODS[method_name]()
    prediction = method.predict(case, GitTools(repo=repo, base_sha=case.base_sha))
    rank = answer_rank(prediction.suspects, case.culprit_sha)

    print(f"Case {case.id} [{case.split}]: {case.fix_subject}")
    print(f"Method: {prediction.method}")
    print(f"Reasoning: {prediction.reasoning}")
    print(f"Tool calls: {prediction.tool_calls}, time: {prediction.seconds:.1f}s")
    print("Suspects:")
    for position, suspect in enumerate(prediction.suspects, start=1):
        marker = "  <-- the culprit" if position == rank else ""
        print(f"  {position:>2}. {suspect}{marker}")
    found = f"rank {rank}" if rank else "not in the suspects"
    print(f"Culprit {case.culprit_sha[:12]} ({case.culprit_subject}): {found}")
    return 0


def _dataset_build(repo: Path, path: Path, cutoff: datetime) -> int:
    print("Building cases from the mlx5 history...")
    result = build_cases(repo, test_cutoff=cutoff)
    save_cases(result.cases, path)

    print(f"\nFix commits found:  {result.candidates:,}")
    for reason in DropReason:
        print(f"  dropped: {reason.value:<40} {result.funnel[reason]:>5,}")
    print(f"  kept:    {'':<40} {result.funnel['kept']:>5,}")
    splits = Counter(case.split for case in result.cases)
    print(f"\nSplit (cutoff {cutoff:%Y-%m-%d}): dev {splits['dev']:,}, test {splits['test']:,}")
    print(f"Saved to {path}")
    return 0


def _dataset_show(path: Path, split: str | None, n: int, seed: int) -> int:
    cases = [case for case in load_cases(path) if split is None or case.split == split]
    for case in random.Random(seed).sample(cases, min(n, len(cases))):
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


def _kernel_fetch(repo: Path) -> int:
    print(f"Fetching the kernel into {repo} (the first run downloads 1-2 GB)...")
    fetch_kernel(repo)
    print("Done.")
    return 0


def _kernel_stats(repo: Path) -> int:
    try:
        commits = list(iter_commits(repo))
    except GitError as error:
        print(f"Could not read the kernel history: {error}")
        print("Run `reg-hunt kernel fetch` first.")
        return 1
    stats = history_stats(commits)
    if stats.first_date is None or stats.last_date is None:
        print("No mlx5 commits found. Run `reg-hunt kernel fetch` first.")
        return 1

    share = 100 * stats.fix_commits / stats.total_commits
    print("mlx5 driver history")
    print(f"  Commits:            {stats.total_commits:,}")
    print(f"  Commits with Fixes: {stats.fix_commits:,} ({share:.1f}%)")
    print(f"  Fixes: tags total:  {stats.fixes_tags:,}")
    print(f"  Date range:         {stats.first_date:%Y-%m-%d} to {stats.last_date:%Y-%m-%d}")
    print()
    print("Fix commits per year:")
    for year in sorted(stats.fix_commits_per_year):
        print(f"  {year}: {stats.fix_commits_per_year[year]:,}")
    print()
    print(f"Latest {SAMPLE_SIZE} fix commits:")
    for commit in [c for c in commits if c.fixes][:SAMPLE_SIZE]:
        _print_fix_sample(commit)
    return 0


def _print_fix_sample(commit: Commit) -> None:
    print(f"  {commit.sha[:12]} {commit.subject}")
    for ref in commit.fixes:
        print(f"    fixes {ref.sha_prefix} {ref.subject or ''}".rstrip())
