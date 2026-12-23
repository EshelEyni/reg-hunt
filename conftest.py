"""Shared test fixtures: a tiny fake kernel repository.

The repo is built once per test session. Each test gets its own copy, so tests may
add commits to it without affecting each other.
"""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from libs.agents.tools import GitTools
from libs.data.dataset import Case
from libs.data.git import run_git

MLX5_FILE = "drivers/net/ethernet/mellanox/mlx5/core/en_main.c"
MLX5_HEADER = "include/linux/mlx5/driver.h"
OTHER_FILE = "drivers/net/ethernet/intel/ice/ice_main.c"

_IDENTITY = ["-c", "user.name=Test Dev", "-c", "user.email=dev@example.com"]


@dataclass
class FakeKernel:
    path: Path
    shas: dict[str, str]


def _commit(repo: Path, file: str, content: str, message: str, date: str) -> str:
    """Write a file and commit it with a fixed author and date."""
    target = repo / file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    run_git(repo, "add", file)
    saved = {key: os.environ.get(key) for key in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE")}
    os.environ["GIT_AUTHOR_DATE"] = os.environ["GIT_COMMITTER_DATE"] = date
    try:
        run_git(repo, *_IDENTITY, "commit", "-q", "-F", "-", input_text=message)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return run_git(repo, "rev-parse", "HEAD").strip()


def _build_fake_kernel(repo: Path) -> dict[str, str]:
    """4 mlx5 commits (2 of them fixes) and 1 commit in another driver."""
    repo.mkdir(parents=True)
    run_git(repo, "init", "-q", "-b", "master")

    shas: dict[str, str] = {}
    shas["add_rx"] = _commit(
        repo,
        MLX5_FILE,
        "int rx_ring_size = 1024;\n",
        "net/mlx5e: Add RX ring size\n\nAdd a configurable RX ring size.\n",
        "2023-03-01T10:00:00+00:00",
    )
    shas["add_header"] = _commit(
        repo,
        MLX5_HEADER,
        "#define MLX5_MAX_PORTS 4\n",
        "net/mlx5: Add max ports define\n",
        "2023-06-01T10:00:00+00:00",
    )
    shas["other_driver"] = _commit(
        repo,
        OTHER_FILE,
        "int ice = 1;\n",
        'ice: Unrelated change\n\nFixes: 0123456789ab ("ice: Old bug")\n',
        "2024-01-01T10:00:00+00:00",
    )
    shas["fix_rx"] = _commit(
        repo,
        MLX5_FILE,
        "int rx_ring_size = 512;\n",
        "net/mlx5e: Fix RX ring overflow\n\n"
        "The ring could overflow under heavy load.\n\n"
        f'Fixes: {shas["add_rx"][:12]} ("net/mlx5e: Add RX ring size")\n'
        "Signed-off-by: Test Dev <dev@example.com>\n",
        "2024-02-01T10:00:00+00:00",
    )
    shas["fix_two"] = _commit(
        repo,
        MLX5_HEADER,
        "#define MLX5_MAX_PORTS 8\n",
        "net/mlx5: Fix max ports\n\n"
        f'Fixes: {shas["add_header"][:12]} ("net/mlx5: Add max ports define")\n'
        f'Fixes: {shas["add_rx"][:12]} ("net/mlx5e: Add RX ring size")\n',
        "2025-05-01T10:00:00+00:00",
    )
    return shas


@pytest.fixture(scope="session")
def _fake_kernel_template(tmp_path_factory: pytest.TempPathFactory) -> FakeKernel:
    repo = tmp_path_factory.mktemp("template") / "linux"
    return FakeKernel(path=repo, shas=_build_fake_kernel(repo))


@pytest.fixture
def fake_kernel(_fake_kernel_template: FakeKernel, tmp_path: Path) -> FakeKernel:
    """A private copy of the fake kernel repo for one test."""
    repo = tmp_path / "linux"
    shutil.copytree(_fake_kernel_template.path, repo)
    return FakeKernel(path=repo, shas=dict(_fake_kernel_template.shas))


@pytest.fixture
def agent_case(fake_kernel: FakeKernel) -> tuple[Case, GitTools, FakeKernel]:
    """The fix_rx case, frozen just before the fix, with its fenced tools."""
    from libs.evals.tests.test_evaluation import _case

    shas = fake_kernel.shas
    base = run_git(fake_kernel.path, "rev-parse", f"{shas['fix_rx']}^").strip()
    case = _case(shas["fix_rx"][:12], base_sha=base, culprit_sha=shas["add_rx"])
    return case, GitTools(fake_kernel.path, base), fake_kernel
