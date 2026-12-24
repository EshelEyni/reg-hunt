"""Tests for the reg-hunt command line: each command, end to end, on a fake kernel."""

from pathlib import Path

import pytest

from apps.cli import __version__
from apps.cli.main import main
from conftest import FakeKernel
from libs.agents.tests.test_baselines import _case as _baseline_case
from libs.agents.tests.test_trace import _small_trace
from libs.agents.trace import trace_path
from libs.data.dataset import save_cases
from libs.evals.tests.test_evaluation import _case


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"reg-hunt {__version__}"


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: reg-hunt" in capsys.readouterr().out


def test_a_command_without_its_action_prints_its_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["eval"]) == 0
    out = capsys.readouterr().out
    assert "usage: reg-hunt eval" in out
    assert "compare" in out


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


def test_cli_build_and_show(
    dataset_kernel: FakeKernel, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "cases.jsonl"
    repo = str(dataset_kernel.path)
    assert main(["dataset", "build", "--repo", repo, "--path", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Fix commits found:  7" in out
    assert "dev 1, test 1" in out

    assert main(["dataset", "show", "--path", str(path), "--split", "test"]) == 0
    out = capsys.readouterr().out
    assert "Large systems report the wrong number of ports." in out
    assert "ANSWER:" in out


def test_cli_predict(
    fake_kernel: FakeKernel, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case = _baseline_case(fake_kernel, "Overflow when rx_ring_size is large.")
    path = tmp_path / "cases.jsonl"
    save_cases([case], path)
    args = ["predict", case.id, "--repo", str(fake_kernel.path), "--path", str(path)]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "<-- the culprit" in out
    assert ": rank 1" in out


def test_cli_sample_refuses_to_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = tmp_path / "cases.jsonl"
    save_cases([_case("a"), _case("b", "test")], dataset)
    out = tmp_path / "sample.txt"
    args = ["eval", "sample", "--path", str(dataset), "--out", str(out)]
    assert main(args) == 0
    assert main(args) == 1
    assert "already exists" in capsys.readouterr().out
    assert main([*args, "--force"]) == 0


def test_cli_shows_a_saved_trace(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run_dir = tmp_path / "claude-v1"
    path = trace_path(run_dir, "abc123")
    path.parent.mkdir(parents=True)
    path.write_text(_small_trace().model_dump_json(), encoding="utf-8")

    assert main(["trace", "claude-v1", "abc123", "--runs-dir", str(tmp_path), "--prompt"]) == 0
    out = capsys.readouterr().out
    assert "Case abc123" in out and "You are a regression hunter." in out

    assert main(["trace", "claude-v1", "missing", "--runs-dir", str(tmp_path)]) == 1
    assert "No trace at" in capsys.readouterr().out
