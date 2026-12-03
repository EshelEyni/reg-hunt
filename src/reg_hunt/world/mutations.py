"""Small code changes: bugs to plant, and harmless edits that act as noise.

Each bug is a classic driver mistake: a loop that reads one item too far, an error
that is ignored, a missing free, or a lock that is never released. Each one is a
one-line or two-line change inside a real mlx5 function, so the agent has to find a
small change in a big, real code base.

The commit message of a bug never says it is a bug. It reads like a normal cleanup,
just like the real commits that introduce bugs.
"""

import random
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath


class BugKind(StrEnum):
    OFF_BY_ONE = "off-by-one"  # A loop reads past the end of an array.
    IGNORED_ERROR = "ignored-error"  # An error check is removed.
    MEMORY_LEAK = "memory-leak"  # A free is removed.
    MISSING_UNLOCK = "missing-unlock"  # An unlock is removed.


@dataclass(frozen=True)
class Change:
    """One edit to one file."""

    path: str
    function: str  # The function that contains the edit.
    line: int  # 1-based line number of the edit, in the old file.
    old_lines: tuple[str, ...]
    new_lines: tuple[str, ...]
    content: str  # The whole new file.
    subject: str
    body: str


@dataclass(frozen=True)
class Bug:
    kind: BugKind
    change: Change


# A function definition in kernel style starts at column 0: `static int foo(...)`.
_FUNCTION = re.compile(r"^[A-Za-z_][\w \t\*]*?\b(\w+)\s*\(")
_NOT_FUNCTIONS = {"if", "for", "while", "switch", "return", "sizeof", "define"}

_LOOP = re.compile(r"^(\s*for \([^;]*;\s*[\w>\-\.]+\s*)<(\s*[^;<=]+;.*)$")
_ERROR_CHECK = re.compile(r"^\s*if \((err|ret)\)\s*$")
_ERROR_ACTION = re.compile(r"^\s*(goto \w+|return (err|ret));\s*$")
_FREE = re.compile(r"^\s*k(v)?free\([\w>\-\.]+\);\s*$")
_UNLOCK = re.compile(r"^\s*(mutex_unlock|spin_unlock|spin_unlock_bh)\(.+\);\s*$")


def enclosing_function(lines: list[str], index: int) -> str | None:
    """The name of the function that contains line `index` (0-based), if any."""
    for position in range(index, -1, -1):
        line = lines[position]
        if line.startswith("}"):
            return None  # We left a function body before finding its start.
        match = _FUNCTION.match(line)
        if match and not line.rstrip().endswith(";") and match.group(1) not in _NOT_FUNCTIONS:
            return match.group(1)
    return None


def prefix(path: str) -> str:
    """The subject prefix the mlx5 maintainers use for a file."""
    name = PurePosixPath(path).name
    return "net/mlx5e" if name.startswith("en") or "/en/" in path else "net/mlx5"


def plant_bug(path: str, text: str, rng: random.Random, kind: BugKind | None = None) -> Bug | None:
    """Plant one random bug in a file (only of `kind`, if given). None if there is no spot."""
    lines = text.split("\n")
    options: list[tuple[BugKind, int]] = []
    for index, line in enumerate(lines):
        if _LOOP.match(line):
            options.append((BugKind.OFF_BY_ONE, index))
        elif (
            _ERROR_CHECK.match(line)
            and index + 1 < len(lines)
            and _ERROR_ACTION.match(lines[index + 1])
        ):
            options.append((BugKind.IGNORED_ERROR, index))
        elif _FREE.match(line):
            options.append((BugKind.MEMORY_LEAK, index))
        elif _UNLOCK.match(line):
            options.append((BugKind.MISSING_UNLOCK, index))
    options = [
        (k, i) for k, i in options if (kind is None or k is kind) and enclosing_function(lines, i)
    ]
    if not options:
        return None
    # Pick the kind first, so common patterns (loops) do not crowd out rare ones.
    kind = rng.choice(sorted({k for k, _ in options}))
    index = rng.choice([i for k, i in options if k == kind])
    function = enclosing_function(lines, index)
    assert function is not None

    old: tuple[str, ...]
    new: tuple[str, ...]
    if kind is BugKind.OFF_BY_ONE:
        old = (lines[index],)
        new = (_LOOP.sub(r"\1<=\2", lines[index]),)
    elif kind is BugKind.IGNORED_ERROR:
        old = (lines[index], lines[index + 1])
        new = ()
    else:
        old = (lines[index],)
        new = ()
    subject, body = _bug_message(kind, path, function, rng)
    content = "\n".join([*lines[:index], *new, *lines[index + len(old) :]])
    change = Change(path, function, index + 1, old, new, content, subject, body)
    return Bug(kind, change)


def _bug_message(kind: BugKind, path: str, function: str, rng: random.Random) -> tuple[str, str]:
    """A commit message that reads like a normal cleanup. It never admits the bug."""
    stem = PurePosixPath(path).stem
    where = rng.choice([f"{function}()", stem])
    subjects = {
        BugKind.OFF_BY_ONE: [f"Make the loop bound in {where} explicit", f"Tidy up {where}"],
        BugKind.IGNORED_ERROR: [
            f"Remove a redundant error check in {where}",
            f"Simplify the error path in {where}",
        ],
        BugKind.MEMORY_LEAK: [f"Drop a duplicate free in {where}", f"Clean up {where}"],
        BugKind.MISSING_UNLOCK: [f"Simplify locking in {where}", f"Tidy up {where}"],
    }
    bodies = {
        BugKind.OFF_BY_ONE: "Write the loop bound so it matches the array size macro.",
        BugKind.IGNORED_ERROR: "The callee cannot fail here, so the check is not needed.",
        BugKind.MEMORY_LEAK: "The buffer is already freed by the cleanup path.",
        BugKind.MISSING_UNLOCK: "The lock is released by the caller.",
    }
    return f"{prefix(path)}: {rng.choice(subjects[kind])}", bodies[kind]


# -- Noise: harmless commits --------------------------------------------------------

_COMMENTS = [
    "Called with the state lock held.",
    "Keep in sync with the firmware interface.",
    "The caller checks the capability bits.",
    "Runs in process context.",
    "Order matters here: see the init flow.",
]


def make_noise(
    path: str, text: str, rng: random.Random, function: str | None = None
) -> Change | None:
    """A harmless edit: add a comment at the top of a function.

    With `function`, the comment goes into that function. The world uses this to put
    a harmless commit on top of a bug, so the latest change to the function is not
    the culprit. That is a common trap in real bug hunts.
    """
    lines = text.split("\n")
    spots = []
    for index, line in enumerate(lines[:-1]):
        if line == "{" and index > 0:
            name = enclosing_function(lines, index - 1)
            if name and (function is None or name == function):
                spots.append((index, name))
    if not spots:
        return None
    index, name = rng.choice(spots)
    comment = rng.choice(_COMMENTS)
    new_line = f"\t/* {comment} */"
    content = "\n".join([*lines[: index + 1], new_line, *lines[index + 1 :]])
    # Harmless commits use the same kind of titles as bugs, so a title gives nothing away.
    where = rng.choice([f"{name}()", PurePosixPath(path).stem])
    title = rng.choice(
        [
            f"Document {name}()",
            f"Tidy up {where}",
            f"Clean up {where}",
            f"Simplify {where}",
            f"Clarify the context of {where}",
        ]
    )
    subject = f"{prefix(path)}: {title}"
    body = "Add a comment that explains the context of this function. No functional change."
    return Change(path, name, index + 2, (), (new_line,), content, subject, body)
