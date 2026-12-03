from pathlib import Path

import pytest

from reg_hunt.cli import main
from reg_hunt.kernel import (
    FixesRef,
    fetch_kernel,
    history_stats,
    iter_commits,
    parse_fixes,
)
from tests.conftest import MLX5_FILE, MLX5_HEADER, OTHER_FILE, FakeKernel


class TestParseFixes:
    def test_standard_line(self) -> None:
        message = 'Some text.\n\nFixes: 1a2b3c4d5e6f ("net/mlx5e: Add thing")\n'
        assert parse_fixes(message) == [
            FixesRef(sha_prefix="1a2b3c4d5e6f", subject="net/mlx5e: Add thing")
        ]

    def test_without_subject(self) -> None:
        assert parse_fixes("Fixes: 1a2b3c4d") == [FixesRef("1a2b3c4d", None)]

    def test_uppercase_sha_is_lowered(self) -> None:
        assert parse_fixes("Fixes: 1A2B3C4D5E6F")[0].sha_prefix == "1a2b3c4d5e6f"

    def test_several_lines(self) -> None:
        message = 'Fixes: aaaaaaaaaaaa ("a")\nFixes: bbbbbbbbbbbb ("b")\n'
        assert [ref.sha_prefix for ref in parse_fixes(message)] == [
            "aaaaaaaaaaaa",
            "bbbbbbbbbbbb",
        ]

    def test_ignores_mentions_inside_sentences(self) -> None:
        assert parse_fixes("This also Fixes: aaaaaaaaaaaa in passing.") == []

    def test_ignores_too_short_sha(self) -> None:
        assert parse_fixes("Fixes: abc123") == []


def test_iter_commits_only_returns_mlx5_commits(fake_kernel: FakeKernel) -> None:
    shas = [commit.sha for commit in iter_commits(fake_kernel.path)]
    expected = ["fix_two", "fix_rx", "add_header", "add_rx"]  # newest first
    assert shas == [fake_kernel.shas[name] for name in expected]


def test_commit_fields_are_parsed(fake_kernel: FakeKernel) -> None:
    fix = next(c for c in iter_commits(fake_kernel.path) if c.sha == fake_kernel.shas["fix_rx"])
    assert fix.subject == "net/mlx5e: Fix RX ring overflow"
    assert fix.author_date.year == 2024
    assert fix.fixes == [FixesRef(fake_kernel.shas["add_rx"][:12], "net/mlx5e: Add RX ring size")]


def test_history_stats(fake_kernel: FakeKernel) -> None:
    stats = history_stats(iter_commits(fake_kernel.path))
    assert stats.total_commits == 4
    assert stats.fix_commits == 2
    assert stats.fixes_tags == 3
    assert stats.first_date is not None and stats.first_date.year == 2023
    assert stats.last_date is not None and stats.last_date.year == 2025
    assert dict(stats.fix_commits_per_year) == {2024: 1, 2025: 1}


def test_fetch_kernel_checks_out_only_mlx5(fake_kernel: FakeKernel, tmp_path: Path) -> None:
    dest = tmp_path / "clone" / "linux"
    fetch_kernel(dest, url=fake_kernel.path.as_uri())
    assert (dest / MLX5_FILE).exists()
    assert (dest / MLX5_HEADER).exists()
    assert not (dest / OTHER_FILE).exists()
    # The full history is still there, so we can read it.
    assert len(list(iter_commits(dest))) == 4


def test_fetch_kernel_twice_is_safe(fake_kernel: FakeKernel, tmp_path: Path) -> None:
    dest = tmp_path / "linux"
    fetch_kernel(dest, url=fake_kernel.path.as_uri())
    fetch_kernel(dest, url=fake_kernel.path.as_uri())
    assert (dest / MLX5_FILE).exists()


def test_cli_stats(fake_kernel: FakeKernel, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["kernel", "stats", "--repo", str(fake_kernel.path)]) == 0
    out = capsys.readouterr().out
    assert "Commits:            4" in out
    assert "Commits with Fixes: 2 (50.0%)" in out
    assert "net/mlx5e: Fix RX ring overflow" in out


def test_cli_stats_without_a_clone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "no-such-repo"
    missing.mkdir()
    assert main(["kernel", "stats", "--repo", str(missing)]) == 1
    assert "Run `reg-hunt kernel fetch` first." in capsys.readouterr().out
