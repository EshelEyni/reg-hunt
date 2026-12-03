"""Shared test fixtures: a tiny fake kernel repository."""

import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from reg_hunt.git import run_git

MLX5_FILE = "drivers/net/ethernet/mellanox/mlx5/core/en_main.c"
MLX5_HEADER = "include/linux/mlx5/driver.h"
OTHER_FILE = "drivers/net/ethernet/intel/ice/ice_main.c"


@dataclass
class FakeKernel:
    path: Path
    shas: dict[str, str]


def _commit(repo: Path, file: str, content: str, message: str, date: str) -> str:
    target = repo / file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    run_git(repo, "add", file)
    os.environ["GIT_AUTHOR_DATE"] = date
    os.environ["GIT_COMMITTER_DATE"] = date
    run_git(repo, "commit", "-q", "-F", "-", input_text=message)
    return run_git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def fake_kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeKernel:
    """A git repo with 4 mlx5 commits (2 of them fixes) and 1 unrelated commit."""
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Dev")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "dev@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Dev")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "dev@example.com")
    monkeypatch.setenv("GIT_AUTHOR_DATE", "")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "")

    repo = tmp_path / "linux"
    repo.mkdir()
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
    return FakeKernel(path=repo, shas=shas)
