"""reg-hunt kernel fetch | stats: get the Linux kernel and look at the mlx5 history."""

from argparse import Namespace

from libs.data.git import GitError
from libs.data.kernel import Commit, fetch_kernel, history_stats, iter_commits

SAMPLE_SIZE = 3  # How many recent fixes `kernel stats` prints.


def fetch(args: Namespace) -> int:
    """Download the kernel into --repo (data/linux by default)."""
    print(f"Fetching the kernel into {args.repo} (the first run downloads 1-2 GB)...")
    fetch_kernel(args.repo)
    print("Done.")
    return 0


def stats(args: Namespace) -> int:
    """Print numbers about the mlx5 history: commits, fixes, fixes per year."""
    try:
        commits = list(iter_commits(args.repo))
    except GitError as error:
        print(f"Could not read the kernel history: {error}")
        print("Run `reg-hunt kernel fetch` first.")
        return 1
    result = history_stats(commits)
    if result.first_date is None or result.last_date is None:
        print("No mlx5 commits found. Run `reg-hunt kernel fetch` first.")
        return 1
    share = 100 * result.fix_commits / result.total_commits
    print("mlx5 driver history")
    print(f"  Commits:            {result.total_commits:,}")
    print(f"  Commits with Fixes: {result.fix_commits:,} ({share:.1f}%)")
    print(f"  Fixes: tags total:  {result.fixes_tags:,}")
    print(f"  Date range:         {result.first_date:%Y-%m-%d} to {result.last_date:%Y-%m-%d}")
    print()
    print("Fix commits per year:")
    for year in sorted(result.fix_commits_per_year):
        print(f"  {year}: {result.fix_commits_per_year[year]:,}")
    print()
    print(f"Latest {SAMPLE_SIZE} fix commits:")
    for commit in [c for c in commits if c.fixes][:SAMPLE_SIZE]:
        _print_fix(commit)
    return 0


def _print_fix(commit: Commit) -> None:
    """One fix commit, and the commit (or commits) it says it fixes."""
    print(f"  {commit.sha[:12]} {commit.subject}")
    for ref in commit.fixes:
        print(f"    fixes {ref.sha_prefix} {ref.subject or ''}".rstrip())
