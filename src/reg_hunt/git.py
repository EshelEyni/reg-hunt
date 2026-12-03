"""A thin wrapper for running git commands."""

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    """Raised when a git command fails."""


def run_git(repo: Path, *args: str, input_text: str | None = None) -> str:
    """Run a git command inside `repo` and return its standard output.

    Raises GitError with git's own error message if the command fails.
    """
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        command = " ".join(["git", *args])
        raise GitError(f"`{command}` failed: {result.stderr.strip()}")
    return result.stdout
