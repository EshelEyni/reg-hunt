"""Tests for the mock world: planting bugs, making commits, CI, and reports."""

import random
from datetime import UTC, datetime
from pathlib import Path

import pytest

from reg_hunt.cli import main
from reg_hunt.dataset import load_cases
from reg_hunt.git import run_git
from reg_hunt.tools import GitTools
from reg_hunt.world.commits import Person, commit_file, read_file
from reg_hunt.world.mutations import BugKind, enclosing_function, make_noise, plant_bug
from reg_hunt.world.world import CORE, World
from tests.conftest import MLX5_FILE, FakeKernel

C_FILE = f"{CORE}/en/fake.c"

C_SOURCE = """\
#include "en.h"

static int fake_fill(struct fake_priv *priv)
{
\tint i;

\tfor (i = 0; i < priv->num; i++)
\t\tpriv->ring[i] = 0;
\treturn 0;
}

static int fake_open(struct fake_priv *priv)
{
\tint err;

\tmutex_lock(&priv->lock);
\terr = fake_alloc(priv);
\tif (err)
\t\tgoto out;
\tkfree(priv->tmp);
out:
\tmutex_unlock(&priv->lock);
\treturn err;
}
"""

ALICE = Person("Alice Test", "alice@mock-team.example")
WHEN = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_enclosing_function() -> None:
    lines = C_SOURCE.split("\n")
    assert enclosing_function(lines, lines.index("\t\tpriv->ring[i] = 0;")) == "fake_fill"
    assert enclosing_function(lines, lines.index("\tkfree(priv->tmp);")) == "fake_open"
    assert enclosing_function(lines, 0) is None


@pytest.mark.parametrize(
    ("kind", "removed", "added"),
    [
        (BugKind.OFF_BY_ONE, "i < priv->num", "i <= priv->num"),
        (BugKind.IGNORED_ERROR, "\tif (err)\n\t\tgoto out;\n", None),
        (BugKind.MEMORY_LEAK, "kfree(priv->tmp);", None),
        (BugKind.MISSING_UNLOCK, "mutex_unlock(&priv->lock);", None),
    ],
)
def test_plant_each_kind(kind: BugKind, removed: str, added: str | None) -> None:
    # Try seeds until this kind comes up. Each seed picks one kind at random.
    for seed in range(100):
        bug = plant_bug(C_FILE, C_SOURCE, random.Random(seed))
        if bug is not None and bug.kind is kind:
            break
    else:
        pytest.fail(f"never planted {kind}")
    assert removed not in bug.change.content
    if added:
        assert added in bug.change.content
    # A planted bug changes only one spot: everything else stays the same.
    assert len(C_SOURCE.split("\n")) - len(bug.change.content.split("\n")) == len(
        bug.change.old_lines
    ) - len(bug.change.new_lines)
    assert bug.change.subject.startswith("net/mlx5e: ")
    assert "bug" not in bug.change.subject.lower() and "fix" not in bug.change.subject.lower()


def test_plant_returns_none_without_a_spot() -> None:
    assert plant_bug(C_FILE, "int x = 1;\n", random.Random(0)) is None


def test_noise_can_target_a_function() -> None:
    change = make_noise(C_FILE, C_SOURCE, random.Random(0), function="fake_open")
    assert change is not None and change.function == "fake_open"
    lines = change.content.split("\n")
    opening = lines.index("static int fake_open(struct fake_priv *priv)")
    assert lines[opening + 2].startswith("\t/* ")  # Right after the opening brace.
    assert make_noise(C_FILE, C_SOURCE, random.Random(0), function="missing") is None


def test_commit_file_changes_only_that_file(fake_kernel: FakeKernel) -> None:
    repo = fake_kernel.path
    head = run_git(repo, "rev-parse", "HEAD").strip()
    sha = commit_file(repo, head, C_FILE, C_SOURCE, "Add fake.c\n", ALICE, WHEN)

    assert read_file(repo, sha, C_FILE) == C_SOURCE
    assert read_file(repo, sha, MLX5_FILE) == read_file(repo, head, MLX5_FILE)
    assert run_git(repo, "rev-parse", f"{sha}^").strip() == head
    info = run_git(repo, "log", "-1", "--format=%an <%ae>|%cI|%s", sha).strip()
    assert info == f"{ALICE.signature}|2026-12-01T12:00:00Z|Add fake.c"
    # The working tree and the current branch did not move.
    assert run_git(repo, "rev-parse", "HEAD").strip() == head


@pytest.fixture
def world(fake_kernel: FakeKernel, tmp_path: Path) -> World:
    repo = fake_kernel.path
    head = run_git(repo, "rev-parse", "HEAD").strip()
    start = commit_file(repo, head, C_FILE, C_SOURCE, "net/mlx5e: Add fake\n", ALICE, WHEN)
    return World.create(repo, tmp_path / "world", seed=3, start=start)


def test_ci_catches_a_bug_and_files_a_case(world: World) -> None:
    bug = world.plant(BugKind.MEMORY_LEAK)
    assert bug is not None
    rng = random.Random(0)
    assert world.run_ci(rng) == []  # Too soon: the CI has not caught it yet.

    while bug.commits_since < bug.detect_after:
        world._noise(rng)
    cases = world.run_ci(rng)

    assert len(cases) == 1
    case = cases[0]
    assert case.split == "world"
    assert case.culprit_sha == bug.culprit_sha
    assert case.base_sha == world.state.head
    assert case.mlx5_commits_between == bug.detect_after
    assert "kmemleak" in case.bug_report and "fake_open" in case.bug_report
    assert bug.culprit_sha[:7] not in case.bug_report
    assert bug.subject not in case.bug_report
    # The agent's fenced tools can see the culprit from the case's starting point.
    assert GitTools(world.repo, case.base_sha).is_visible_commit(bug.culprit_sha)
    assert world.run_ci(rng) == []  # Each bug is reported once.


def test_world_saves_and_loads(world: World) -> None:
    world.state.bug_rate = 1.0
    for _ in range(3):
        world.tick()
    loaded = World.load(world.repo, world.folder)
    assert loaded.state == world.state
    assert load_cases(world.cases_path) == world.state.cases
    branch = run_git(world.repo, "rev-parse", "refs/heads/reg-hunt-world").strip()
    assert branch == world.state.head
    assert len(world.state.commits) >= 3


def test_same_seed_same_world(fake_kernel: FakeKernel, tmp_path: Path) -> None:
    def subjects(folder: str) -> list[str]:
        repo = fake_kernel.path
        head = run_git(repo, "rev-parse", "HEAD").strip()
        start = commit_file(repo, head, C_FILE, C_SOURCE, "net/mlx5e: Add fake\n", ALICE, WHEN)
        world = World.create(repo, tmp_path / folder, seed=7, start=start)
        world.state.bug_rate = 0.5
        for _ in range(2):
            world.tick()
        return [commit.subject for commit in world.state.commits]

    assert subjects("a") == subjects("b")


def test_cli_world_commands(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    common = ["--repo", str(world.repo), "--world-dir", str(world.folder)]
    assert main(["world", "plant", "--kind", "off-by-one", *common]) == 0
    assert "Planted a off-by-one bug in fake_fill()" in capsys.readouterr().out
    assert main(["world", "log", *common]) == 0
    assert "BUG " in capsys.readouterr().out
    assert main(["world", "status", "--world-dir", str(tmp_path / "none")]) == 1
    assert main(["world", "init", *common]) == 1  # Refuses to replace a world.
