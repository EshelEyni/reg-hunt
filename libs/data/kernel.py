"""Fetch the Linux kernel repository and read the mlx5 driver's history.

The clone is "blobless": it downloads every commit and folder listing, but no file
contents. Git fetches file contents later, only when a command needs them. We then
check out only the mlx5 folders. A full checkout would also fail on Windows, because
some kernel files have names Windows does not allow (for example `aux.c`).
"""

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from libs.data.git import run_git

KERNEL_URL = "https://github.com/torvalds/linux.git"
KERNEL_BRANCH = "master"
DEFAULT_KERNEL_DIR = Path("data/linux")

# The mlx5 driver: the main driver folder and its shared header files.
MLX5_PATHS: tuple[str, ...] = (
    "drivers/net/ethernet/mellanox/mlx5",
    "include/linux/mlx5",
)

# A kernel fix names the commit it fixes like this:
#   Fixes: 1a2b3c4d5e6f ("net/mlx5e: Subject of the buggy commit")
FIXES_RE = re.compile(
    r"^[ \t]*Fixes:[ \t]*(?P<sha>[0-9a-fA-F]{8,40})\b(?:[ \t]*\(\"?(?P<subject>.*?)\"?\))?",
    re.MULTILINE,
)

# Separators for `git log` output. They never appear in commit messages.
_FIELD_SEP = "\x1f"
_RECORD_SEP = "\x1e"


@dataclass(frozen=True)
class FixesRef:
    """One `Fixes:` line: a reference to the commit that introduced a bug."""

    sha_prefix: str
    subject: str | None


@dataclass(frozen=True)
class Commit:
    sha: str
    author_date: datetime
    commit_date: datetime
    subject: str
    body: str

    @property
    def fixes(self) -> list[FixesRef]:
        return parse_fixes(self.body)


@dataclass
class HistoryStats:
    total_commits: int = 0
    fix_commits: int = 0
    fixes_tags: int = 0
    first_date: datetime | None = None
    last_date: datetime | None = None
    fix_commits_per_year: Counter[int] = field(default_factory=Counter)


def parse_fixes(message: str) -> list[FixesRef]:
    """Return every `Fixes:` reference in a commit message."""
    return [
        FixesRef(sha_prefix=match["sha"].lower(), subject=match["subject"])
        for match in FIXES_RE.finditer(message)
    ]


def fetch_kernel(
    dest: Path = DEFAULT_KERNEL_DIR,
    url: str = KERNEL_URL,
    paths: Sequence[str] = MLX5_PATHS,
) -> None:
    """Clone the kernel (if needed) and check out only the given folders."""
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        run_git(
            dest.parent,
            "clone",
            "--filter=blob:none",
            "--no-checkout",
            "--single-branch",
            "--branch",
            KERNEL_BRANCH,
            url,
            dest.name,
        )
    run_git(dest, "config", "core.longpaths", "true")
    run_git(dest, "sparse-checkout", "set", *paths)
    run_git(dest, "checkout", KERNEL_BRANCH)
    if is_partial_clone(dest):
        # Download every past version of the checked-out folders in large batches.
        # Without this, commands that read old file contents (`git log -S`, `git grep`
        # on an old commit) fetch one file at a time, and a single search takes minutes.
        run_git(dest, "backfill", "--sparse")


def is_partial_clone(repo: Path) -> bool:
    """True if the clone was made with a filter and can fetch missing files later."""
    return (
        run_git(repo, "config", "--get", "remote.origin.promisor", ok_codes=(0, 1)).strip()
        == "true"
    )


def iter_commits(repo: Path, paths: Sequence[str] = MLX5_PATHS) -> Iterator[Commit]:
    """Yield non-merge commits that touch the given paths, newest first."""
    log_format = _FIELD_SEP.join(["%H", "%aI", "%cI", "%s", "%b"]) + _RECORD_SEP
    output = run_git(repo, "log", "--no-merges", f"--format={log_format}", "--", *paths)
    for record in output.split(_RECORD_SEP):
        record = record.strip("\n")
        if not record:
            continue
        sha, author_date, commit_date, subject, body = record.split(_FIELD_SEP, 4)
        yield Commit(
            sha=sha,
            author_date=datetime.fromisoformat(author_date),
            commit_date=datetime.fromisoformat(commit_date),
            subject=subject,
            body=body,
        )


def history_stats(commits: Iterable[Commit]) -> HistoryStats:
    """Count commits and `Fixes:` tags in a commit history."""
    stats = HistoryStats()
    for commit in commits:
        stats.total_commits += 1
        date = commit.author_date
        if stats.first_date is None or date < stats.first_date:
            stats.first_date = date
        if stats.last_date is None or date > stats.last_date:
            stats.last_date = date
        fixes = commit.fixes
        if fixes:
            stats.fix_commits += 1
            stats.fixes_tags += len(fixes)
            stats.fix_commits_per_year[date.year] += 1
    return stats
