"""Build test cases from real mlx5 bugs, using `Fixes:` tags as ground truth.

Each case gives the agent a bug report and a starting point in history. The hidden
answer is the commit that introduced the bug, named by the fix commit's `Fixes:` line.
"""

import re
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from reg_hunt.git import run_git, try_git
from reg_hunt.kernel import MLX5_PATHS, Commit, iter_commits

DEFAULT_DATASET_PATH = Path("data/dataset/mlx5_cases.jsonl")

# Fixes that landed after this date go to the test split. It sits after the model's
# training data, so the model cannot have seen the test bugs or their fixes.
DEFAULT_TEST_CUTOFF = datetime(2026, 7, 1, tzinfo=UTC)

# Trailer lines at the end of kernel commit messages. They hold names and links, not
# bug details. `Fixes:` is one of them and holds the answer, so it must go.
_TRAILER_RE = re.compile(
    r"^[ \t]*(?:[A-Za-z]+(?:-[A-Za-z]+)*-by|Fixes|Link|Closes|Cc|CC|Message-I[Dd]|Change-Id)"
    r"[ \t]*:.*\n?",
    re.MULTILINE,
)
# A commit hash in prose: 7 to 40 hex characters with at least one digit, so that
# ordinary words made of the letters a-f ("added", "decade") are left alone.
_SHA_RE = re.compile(r"\b(?=[0-9a-f]*[0-9])[0-9a-f]{7,40}\b")
_EXTRA_BLANK_LINES_RE = re.compile(r"\n{3,}")

Split = Literal["dev", "test", "world"]  # "world": cases from the mock world.


class DropReason(StrEnum):
    MULTIPLE_FIXES = "has more than one Fixes: line"
    CULPRIT_UNKNOWN = "culprit sha is unknown or ambiguous"
    CULPRIT_NOT_BEFORE_FIX = "culprit is not in the fix's history"
    CULPRIT_OUTSIDE_MLX5 = "culprit does not touch mlx5"
    REPORT_LEAKS_CULPRIT = "bug report names the culprit"


class Case(BaseModel):
    """One test case. Fields starting with `culprit_` are the hidden answer."""

    id: str
    split: Split
    bug_report: str
    base_sha: str  # The agent sees the repo as of this commit: the parent of the fix.
    fix_sha: str
    fix_subject: str
    fix_date: datetime
    culprit_sha: str
    culprit_subject: str
    culprit_date: datetime
    mlx5_commits_between: int  # How many mlx5 commits sit between the culprit and the fix.


@dataclass
class BuildResult:
    cases: list[Case]
    funnel: Counter[str]
    candidates: int


def make_bug_report(fix: Commit) -> str:
    """Turn a fix commit's message into a bug report without trailers or hashes."""
    body = _TRAILER_RE.sub("", fix.body)
    body = _SHA_RE.sub("<commit>", body)
    body = _EXTRA_BLANK_LINES_RE.sub("\n\n", body).strip()
    subject = _SHA_RE.sub("<commit>", fix.subject)
    return f"{subject}\n\n{body}".strip()


def report_leaks_culprit(report: str, culprit_subject: str) -> bool:
    return culprit_subject.strip().lower() in report.lower()


def resolve_shas(repo: Path, prefixes: Sequence[str]) -> dict[str, str]:
    """Map each sha prefix to a full commit sha. Unknown and ambiguous ones are left out."""
    if not prefixes:
        return {}
    queries = "".join(f"{prefix}^{{commit}}\n" for prefix in prefixes)
    output = run_git(
        repo, "cat-file", "--batch-check=%(objectname) %(objecttype)", input_text=queries
    )
    resolved: dict[str, str] = {}
    for prefix, line in zip(prefixes, output.splitlines(), strict=True):
        parts = line.split()
        if len(parts) == 2 and parts[1] == "commit":
            resolved[prefix] = parts[0]
    return resolved


def build_cases(
    repo: Path,
    paths: Sequence[str] = MLX5_PATHS,
    test_cutoff: datetime = DEFAULT_TEST_CUTOFF,
    workers: int = 8,
) -> BuildResult:
    """Turn every mlx5 fix commit into a test case, or record why it was dropped."""
    commits = list(iter_commits(repo, paths))
    by_sha = {commit.sha: commit for commit in commits}
    fixes = [commit for commit in commits if commit.fixes]
    funnel: Counter[str] = Counter()

    single = []
    for fix in fixes:
        if len(fix.fixes) > 1:
            funnel[DropReason.MULTIPLE_FIXES] += 1
        else:
            single.append(fix)

    resolved = resolve_shas(repo, sorted({fix.fixes[0].sha_prefix for fix in single}))
    pairs: list[tuple[Commit, Commit]] = []
    for fix in single:
        culprit_sha = resolved.get(fix.fixes[0].sha_prefix)
        if culprit_sha is None:
            funnel[DropReason.CULPRIT_UNKNOWN] += 1
            continue
        culprit = by_sha.get(culprit_sha)
        if culprit is None:
            # Not an mlx5 commit, or not on this branch at all. Tell the two apart.
            if try_git(repo, "merge-base", "--is-ancestor", culprit_sha, fix.sha):
                funnel[DropReason.CULPRIT_OUTSIDE_MLX5] += 1
            else:
                funnel[DropReason.CULPRIT_NOT_BEFORE_FIX] += 1
            continue
        if report_leaks_culprit(make_bug_report(fix), culprit.subject):
            funnel[DropReason.REPORT_LEAKS_CULPRIT] += 1
            continue
        pairs.append((fix, culprit))

    def check(pair: tuple[Commit, Commit]) -> Case | None:
        fix, culprit = pair
        if not try_git(repo, "merge-base", "--is-ancestor", culprit.sha, fix.sha):
            return None
        between = run_git(
            repo, "rev-list", "--count", "--no-merges", f"{culprit.sha}..{fix.sha}^", "--", *paths
        )
        return Case(
            id=fix.sha[:12],
            split="test" if fix.commit_date >= test_cutoff else "dev",
            bug_report=make_bug_report(fix),
            base_sha=run_git(repo, "rev-parse", f"{fix.sha}^").strip(),
            fix_sha=fix.sha,
            fix_subject=fix.subject,
            fix_date=fix.commit_date,
            culprit_sha=culprit.sha,
            culprit_subject=culprit.subject,
            culprit_date=culprit.commit_date,
            mlx5_commits_between=int(between.strip()),
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(check, pairs))

    cases = []
    for result in results:
        if result is None:
            funnel[DropReason.CULPRIT_NOT_BEFORE_FIX] += 1
        else:
            cases.append(result)
    funnel["kept"] = len(cases)
    return BuildResult(cases=cases, funnel=funnel, candidates=len(fixes))


def save_cases(cases: Sequence[Case], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for case in cases:
            file.write(case.model_dump_json() + "\n")


def load_cases(path: Path) -> list[Case]:
    with path.open(encoding="utf-8") as file:
        return [Case.model_validate_json(line) for line in file if line.strip()]
