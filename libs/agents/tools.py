"""Git tools for the agent, fenced in time.

Every tool sees the repository only as it was at `base_sha`, the commit just before the
fix. The fix and everything after it would give the answer away, so the tools must
never show them. Three layers keep the fence:

1. Every command runs against `base_sha`, never HEAD or a branch name.
2. Commit ids from the agent must be plain hex. That blocks git revision tricks such
   as `HEAD`, `master`, `@{1}`, or `:/text` (which searches all of history).
3. A commit the agent asks about must be an ancestor of `base_sha`.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from libs.data.git import GitError, run_git, try_git
from libs.data.kernel import MLX5_PATHS

MAX_OUTPUT_CHARS = 20_000
MAX_LOG_COUNT = 100
MAX_GREP_LINES = 200
MAX_FILE_LINES = 500

_SHA_RE = re.compile(r"[0-9a-fA-F]{7,40}")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class ToolError(ValueError):
    """A tool call the agent made with bad input. The message is shown to the agent."""


@dataclass
class GitTools:
    repo: Path
    base_sha: str
    default_paths: Sequence[str] = MLX5_PATHS
    _ancestor_cache: dict[str, bool] = field(default_factory=dict, repr=False)

    # -- Tools -----------------------------------------------------------------

    def git_log(
        self,
        path: str | None = None,
        message_contains: str | None = None,
        code_change: str | None = None,
        since: str | None = None,
        until: str | None = None,
        max_count: int = 30,
        skip: int = 0,
    ) -> str:
        """List commits before the bug was fixed, newest first.

        path: only commits that touch this file or folder (default: the mlx5 driver).
        message_contains: only commits whose message contains this text (no case).
        code_change: only commits that add or remove this exact text in the code.
        since / until: only commits from this date range (YYYY-MM-DD).
        """
        args = ["log", "--no-merges", "--format=%h %as %s"]
        args.append(f"--max-count={_clamp(max_count, 1, MAX_LOG_COUNT)}")
        args.append(f"--skip={max(skip, 0)}")
        if message_contains:
            args += ["-i", "--fixed-strings", f"--grep={message_contains}"]
        if code_change:
            args.append(f"-S{code_change}")
        if since:
            args.append(f"--since={_check_date(since)}")
        if until:
            args.append(f"--until={_check_date(until)}")
        args += [self.base_sha, "--", *self._paths(path)]
        return _limit(self._git(*args)) or "No commits match."

    def git_show(self, sha: str, path: str | None = None) -> str:
        """Show a commit's message and its diff (optionally only for one path)."""
        full_sha = self._check_commit(sha)
        args = ["show", "--format=commit %H%nDate: %as%n%n%B", "--stat", "--patch", full_sha]
        if path:
            args += ["--", _check_path(path)]
        return _limit(self._git(*args))

    def git_blame(self, path: str, start_line: int, end_line: int) -> str:
        """Show which commit last changed each line in a range of a file."""
        path = _check_path(path)
        start = max(start_line, 1)
        end = _clamp(end_line, start, start + MAX_FILE_LINES - 1)
        output = self._git(
            "blame", "-s", "--abbrev=12", "-L", f"{start},{end}", self.base_sha, "--", path
        )
        return _limit(output)

    def grep_code(self, pattern: str, path: str | None = None) -> str:
        """Search the code for a regular expression. Returns `path:line:text` lines."""
        if not pattern:
            raise ToolError("pattern must not be empty.")
        prefix = f"{self.base_sha}:"
        output = self._git(
            "grep",
            "-n",
            "-I",
            "-E",
            "-e",
            pattern,
            self.base_sha,
            "--",
            *self._paths(path),
            ok_codes=(0, 1),  # 1 means no matches
        )
        lines = [line.removeprefix(prefix) for line in output.splitlines()]
        if len(lines) > MAX_GREP_LINES:
            extra = len(lines) - MAX_GREP_LINES
            lines = [*lines[:MAX_GREP_LINES], f"[... {extra} more matches. Narrow the search.]"]
        return _limit("\n".join(lines)) or "No matches."

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        """Read a file with line numbers (at most 500 lines per call)."""
        path = _check_path(path)
        lines = self._git("show", f"{self.base_sha}:{path}").splitlines()
        start = max(start_line, 1)
        end = min(end_line or len(lines), len(lines), start + MAX_FILE_LINES - 1)
        numbered = [f"{n:>6}  {lines[n - 1]}" for n in range(start, end + 1)]
        footer = f"[lines {start}-{end} of {len(lines)}]"
        return _limit("\n".join([*numbered, footer]))

    def list_files(self, path: str) -> str:
        """List the files and folders inside a folder."""
        path = _check_path(path).rstrip("/")
        output = self._git("ls-tree", "--name-only", f"{self.base_sha}:{path}")
        return _limit(output) or "The folder is empty."

    # -- Fence and helpers -----------------------------------------------------

    def is_visible_commit(self, sha: str) -> bool:
        """True if `sha` names a real commit at or before base_sha (used by the eval)."""
        try:
            self._check_commit(sha)
        except ToolError:
            return False
        return True

    def _check_commit(self, sha: str) -> str:
        """Resolve a commit id and make sure it is in the past of base_sha."""
        sha = sha.strip()
        if not _SHA_RE.fullmatch(sha):
            raise ToolError(f"{sha!r} is not a commit id. Use 7 to 40 hex characters.")
        try:
            full_sha = run_git(self.repo, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
        except GitError:
            raise ToolError(f"Unknown commit {sha}.") from None
        full_sha = full_sha.strip()
        if full_sha not in self._ancestor_cache:
            self._ancestor_cache[full_sha] = full_sha == self.base_sha or try_git(
                self.repo, "merge-base", "--is-ancestor", full_sha, self.base_sha
            )
        if not self._ancestor_cache[full_sha]:
            # Same message as an unknown commit, so the agent learns nothing about the future.
            raise ToolError(f"Unknown commit {sha}.")
        return full_sha

    def _paths(self, path: str | None) -> list[str]:
        return [_check_path(path)] if path else list(self.default_paths)

    def _git(self, *args: str, ok_codes: tuple[int, ...] = (0,)) -> str:
        try:
            return run_git(self.repo, *args, ok_codes=ok_codes)
        except GitError as error:
            raise ToolError(str(error).replace(self.base_sha, "<base>")) from None


def _check_path(path: str) -> str:
    path = path.strip().replace("\\", "/").removeprefix("./")
    if not path or path.startswith(("/", "-")) or ".." in path.split("/") or ":" in path:
        raise ToolError(f"{path!r} is not a valid path inside the kernel repository.")
    return path


def _check_date(value: str) -> str:
    if not _DATE_RE.fullmatch(value):
        raise ToolError(f"{value!r} is not a date. Use YYYY-MM-DD.")
    return value


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(value, high))


def _limit(text: str) -> str:
    text = text.rstrip()
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + "\n[... output truncated. Ask for less.]"
