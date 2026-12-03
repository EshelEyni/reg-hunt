"""Make commits without a working tree.

The kernel clone has no full checkout (some file names are illegal on Windows), so we
build commits with git's low-level commands. We write the new file as a blob, rebuild
only the trees on the path from the root down to that file, and create the commit.
Nothing on disk changes except git's object store and one branch ref.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from reg_hunt.git import run_git

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # Every git knows this sha.


@dataclass(frozen=True)
class Person:
    name: str
    email: str

    @property
    def signature(self) -> str:
        return f"{self.name} <{self.email}>"


def read_file(repo: Path, commit: str, path: str) -> str:
    return run_git(repo, "show", f"{commit}:{path}")


def list_files(repo: Path, commit: str, folder: str) -> list[str]:
    output = run_git(repo, "ls-tree", "-r", "--name-only", commit, "--", folder)
    return output.splitlines()


def commit_file(
    repo: Path,
    parent: str,
    path: str,
    content: str,
    message: str,
    author: Person,
    date: datetime,
) -> str:
    """Create a commit on top of `parent` that sets one file's content. Returns its sha."""
    blob = run_git(repo, "hash-object", "-w", "--stdin", input_text=content).strip()
    root = run_git(repo, "rev-parse", f"{parent}^{{tree}}").strip()
    tree = _replace(repo, root, path.split("/"), blob)
    stamp = date.isoformat()
    env = {
        "GIT_AUTHOR_NAME": author.name,
        "GIT_AUTHOR_EMAIL": author.email,
        "GIT_AUTHOR_DATE": stamp,
        "GIT_COMMITTER_NAME": author.name,
        "GIT_COMMITTER_EMAIL": author.email,
        "GIT_COMMITTER_DATE": stamp,
    }
    return run_git(
        repo, "commit-tree", tree, "-p", parent, "-F", "-", input_text=message, env=env
    ).strip()


def _replace(repo: Path, tree: str, parts: list[str], blob: str) -> str:
    """A copy of `tree` with the file at `parts` pointing to `blob`. Returns the new tree.

    `--missing` skips the check that every entry exists locally. The clone is blobless,
    so most files outside mlx5 are not downloaded, and that is fine.
    """
    entries = _entries(repo, tree)
    name = parts[0]
    if len(parts) == 1:
        mode = entries.get(name, ("100644", "blob", ""))[0]
        entries[name] = (mode, "blob", blob)
    else:
        # A new folder starts from git's built-in empty tree.
        subtree = entries[name][2] if name in entries else EMPTY_TREE
        entries[name] = ("040000", "tree", _replace(repo, subtree, parts[1:], blob))
    lines = "".join(
        f"{mode} {kind} {sha}\t{entry}\0" for entry, (mode, kind, sha) in entries.items()
    )
    return run_git(repo, "mktree", "-z", "--missing", input_text=lines).strip()


def _entries(repo: Path, tree: str) -> dict[str, tuple[str, str, str]]:
    """name -> (mode, type, sha) for each entry of a tree."""
    entries: dict[str, tuple[str, str, str]] = {}
    for record in run_git(repo, "ls-tree", "-z", tree).split("\0"):
        if not record:
            continue
        info, name = record.split("\t", 1)
        mode, kind, sha = info.split(" ")
        entries[name] = (mode, kind, sha)
    return entries
