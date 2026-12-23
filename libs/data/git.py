"""A thin wrapper for running git commands."""

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path


class GitError(RuntimeError):
    """Raised when a git command fails."""


def _run(
    repo: Path,
    args: tuple[str, ...],
    input_text: str | None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={**os.environ, **env} if env else None,
    )


def try_git(repo: Path, *args: str) -> bool:
    """Run a yes/no git command (like `merge-base --is-ancestor`). True if it exits with 0."""
    return _run(repo, args, None).returncode == 0


def run_git(
    repo: Path,
    *args: str,
    input_text: str | None = None,
    ok_codes: tuple[int, ...] = (0,),
    env: Mapping[str, str] | None = None,
) -> str:
    """Run a git command inside `repo` and return its standard output.

    Raises GitError with git's own error message if the exit code is not in `ok_codes`.
    Some commands use exit code 1 for "nothing found" (`git grep`), not for errors.
    `env` adds environment variables, like a commit's author and date.
    """
    result = _run(repo, args, input_text, env)
    if result.returncode not in ok_codes:
        command = " ".join(["git", *args])
        raise GitError(f"`{command}` failed: {result.stderr.strip()}")
    return result.stdout
