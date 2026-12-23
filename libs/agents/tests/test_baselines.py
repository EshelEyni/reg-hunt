from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.cli.main import main
from conftest import FakeKernel
from libs.agents.baselines import KeywordBaseline, RecencyBaseline, extract_identifiers
from libs.agents.prediction import answer_rank, parse_log
from libs.agents.tools import GitTools
from libs.data.dataset import Case, save_cases
from libs.data.git import run_git


def _case(fake_kernel: FakeKernel, report: str) -> Case:
    """A case for the `fix_rx` bug, with a custom bug report."""
    shas = fake_kernel.shas
    date = datetime(2024, 2, 1, tzinfo=UTC)
    return Case(
        id=shas["fix_rx"][:12],
        split="dev",
        bug_report=report,
        base_sha=run_git(fake_kernel.path, "rev-parse", f"{shas['fix_rx']}^").strip(),
        fix_sha=shas["fix_rx"],
        fix_subject="net/mlx5e: Fix RX ring overflow",
        fix_date=date,
        culprit_sha=shas["add_rx"],
        culprit_subject="net/mlx5e: Add RX ring size",
        culprit_date=date,
        mlx5_commits_between=1,
    )


class TestExtractIdentifiers:
    def test_finds_each_kind(self) -> None:
        report = (
            "The path used sq->channel->netdev in mlx5e_ptp_poll_ts_cq(). "
            "Check MLX5_CAP_GEN before calling mlx5_eswitch_block_mode."
        )
        assert extract_identifiers(report) == [
            "sq->channel->netdev",
            "mlx5e_ptp_poll_ts_cq",
            "mlx5_eswitch_block_mode",
            "MLX5_CAP_GEN",
        ]

    def test_ignores_short_names_and_plain_words(self) -> None:
        assert extract_identifiers("Fix a_b and the RX ring under heavy load.") == []

    def test_respects_the_limit(self) -> None:
        report = " ".join(f"name_number_{i}" for i in range(10))
        assert len(extract_identifiers(report, limit=3)) == 3


class TestAnswerRank:
    def test_matches_abbreviated_ids(self) -> None:
        assert answer_rank(["1111111", "abcdef12"], "abcdef1234567890") == 2

    def test_missing(self) -> None:
        assert answer_rank(["1111111"], "abcdef1234567890") is None

    def test_too_short_ids_never_match(self) -> None:
        assert answer_rank(["abc"], "abcdef1234567890") is None


def test_parse_log() -> None:
    assert parse_log("abc1234 2024-01-01 Subject one\ndef5678 2024-01-02 Two") == [
        "abc1234",
        "def5678",
    ]
    assert parse_log("No commits match.") == []


def test_recency_baseline_returns_latest_commits(fake_kernel: FakeKernel) -> None:
    case = _case(fake_kernel, "Something broke.")
    prediction = RecencyBaseline().predict(case, GitTools(fake_kernel.path, case.base_sha))
    # Newest first: add_header, then add_rx. The future fix is never a suspect.
    assert answer_rank(prediction.suspects, fake_kernel.shas["add_header"]) == 1
    assert answer_rank(prediction.suspects, fake_kernel.shas["add_rx"]) == 2
    assert answer_rank(prediction.suspects, fake_kernel.shas["fix_rx"]) is None


def test_keyword_baseline_finds_the_commit_that_added_the_name(fake_kernel: FakeKernel) -> None:
    case = _case(fake_kernel, "Overflow when rx_ring_size is large.")
    prediction = KeywordBaseline().predict(case, GitTools(fake_kernel.path, case.base_sha))
    assert answer_rank(prediction.suspects, case.culprit_sha) == 1
    assert prediction.tool_calls == 2  # One search, then one call to fill up the list.
    assert "rx_ring_size: 1 commits" in prediction.reasoning


def test_keyword_baseline_without_names_falls_back_to_recency(fake_kernel: FakeKernel) -> None:
    case = _case(fake_kernel, "The ring overflows under heavy load.")
    prediction = KeywordBaseline().predict(case, GitTools(fake_kernel.path, case.base_sha))
    assert answer_rank(prediction.suspects, fake_kernel.shas["add_header"]) == 1
    assert prediction.reasoning == "No code names found in the report."


def test_cli_predict(
    fake_kernel: FakeKernel, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case = _case(fake_kernel, "Overflow when rx_ring_size is large.")
    path = tmp_path / "cases.jsonl"
    save_cases([case], path)
    args = ["predict", case.id, "--repo", str(fake_kernel.path), "--path", str(path)]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "<-- the culprit" in out
    assert ": rank 1" in out
