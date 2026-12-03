"""Command-line entry point for reg-hunt."""

import argparse
from collections.abc import Sequence
from pathlib import Path

from reg_hunt import __version__
from reg_hunt.git import GitError
from reg_hunt.kernel import (
    DEFAULT_KERNEL_DIR,
    Commit,
    fetch_kernel,
    history_stats,
    iter_commits,
)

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
        sub.add_argument(
            "--repo",
            type=Path,
            default=DEFAULT_KERNEL_DIR,
            help=f"Path to the kernel clone (default: {DEFAULT_KERNEL_DIR}).",
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "kernel" and args.kernel_command == "fetch":
        return _kernel_fetch(args.repo)
    if args.command == "kernel" and args.kernel_command == "stats":
        return _kernel_stats(args.repo)
    parser.print_help()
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
