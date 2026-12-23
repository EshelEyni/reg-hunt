from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.cli.main import main
from conftest import FakeKernel
from libs.agents.prediction import Prediction
from libs.agents.tools import GitTools
from libs.data.dataset import Case, save_cases
from libs.data.git import run_git
from libs.evals.evaluation import (
    ScoredPrediction,
    difficulty,
    format_compare,
    format_report,
    load_results,
    load_sample,
    make_sample,
    run_eval,
    save_sample,
    summarize,
    wilson_interval,
)

DATE = datetime(2024, 1, 1, tzinfo=UTC)


def _case(case_id: str, split: str = "dev", between: int = 10, **fields: str) -> Case:
    values: dict[str, object] = {
        "id": case_id,
        "split": split,
        "bug_report": "report",
        "base_sha": "0" * 40,
        "fix_sha": "1" * 40,
        "fix_subject": "fix",
        "fix_date": DATE,
        "culprit_sha": "2" * 40,
        "culprit_subject": "culprit",
        "culprit_date": DATE,
        "mlx5_commits_between": between,
    }
    values.update(fields)
    return Case.model_validate(values)


@dataclass
class FixedMethod:
    """Returns given suspects, or raises if told to."""

    suspects: list[str]
    name: str = "fixed"
    crash: bool = False

    def predict(self, case: Case, tools: GitTools) -> Prediction:
        if self.crash:
            raise RuntimeError("boom")
        return Prediction(case_id=case.id, method=self.name, suspects=self.suspects, seconds=1.0)


@pytest.mark.parametrize(
    ("between", "expected"),
    [(0, "near"), (100, "near"), (101, "mid"), (1000, "mid"), (1001, "far")],
)
def test_difficulty_buckets(between: int, expected: str) -> None:
    assert difficulty(_case("a", between=between)) == expected


class TestSample:
    def test_all_test_cases_and_some_dev_cases(self) -> None:
        cases = [_case(f"dev{i}") for i in range(10)] + [
            _case(f"test{i}", "test") for i in range(3)
        ]
        ids = make_sample(cases, dev_size=4)
        assert len(ids) == 7
        assert {f"test{i}" for i in range(3)} <= set(ids)
        assert make_sample(cases, dev_size=4) == ids  # Same seed, same sample.

    def test_round_trip(self, tmp_path: Path) -> None:
        cases = [_case("a"), _case("b"), _case("c")]
        save_sample(["c", "a"], tmp_path / "sample.txt")
        assert [c.id for c in load_sample(tmp_path / "sample.txt", cases)] == ["c", "a"]

    def test_missing_case(self, tmp_path: Path) -> None:
        save_sample(["nope"], tmp_path / "sample.txt")
        with pytest.raises(ValueError, match="not in the dataset"):
            load_sample(tmp_path / "sample.txt", [_case("a")])


def test_wilson_interval() -> None:
    assert wilson_interval(0, 0) == (0.0, 0.0)
    low, high = wilson_interval(5, 10)
    assert low == pytest.approx(0.237, abs=0.001)
    assert high == pytest.approx(0.763, abs=0.001)
    assert wilson_interval(0, 20)[0] == 0.0


@pytest.fixture
def real_case(fake_kernel: FakeKernel) -> Case:
    """A case on the fake repo: `fix_rx` fixed a bug from `add_rx`."""
    shas = fake_kernel.shas
    base = run_git(fake_kernel.path, "rev-parse", f"{shas['fix_rx']}^").strip()
    return _case(
        shas["fix_rx"][:12],
        base_sha=base,
        fix_sha=shas["fix_rx"],
        culprit_sha=shas["add_rx"],
    )


def test_run_eval_scores_rank_and_invalid_suspects(
    fake_kernel: FakeKernel, real_case: Case, tmp_path: Path
) -> None:
    shas = fake_kernel.shas
    # The culprit, a made-up id, and the future fix: two of the three are invalid.
    method = FixedMethod([shas["add_rx"][:12], "deadbeef1234", shas["fix_rx"][:12]])
    [result] = run_eval(method, [real_case], fake_kernel.path, tmp_path / "run")
    assert result.rank == 1
    assert result.invalid_suspects == 2
    assert result.split == "dev" and result.difficulty == "near"


def test_run_eval_records_crashes(fake_kernel: FakeKernel, real_case: Case, tmp_path: Path) -> None:
    [result] = run_eval(
        FixedMethod([], crash=True), [real_case], fake_kernel.path, tmp_path / "run"
    )
    assert result.prediction.error == "RuntimeError: boom"
    assert result.rank is None


def test_run_eval_resumes(fake_kernel: FakeKernel, real_case: Case, tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_eval(FixedMethod([fake_kernel.shas["add_rx"]]), [real_case], fake_kernel.path, run_dir)
    # The second run would crash on every case, but the case is already done.
    results = run_eval(FixedMethod([], crash=True), [real_case], fake_kernel.path, run_dir)
    assert [r.rank for r in results] == [1]
    assert len(load_results(run_dir)) == 1


def _scored(case: Case, rank: int | None) -> ScoredPrediction:
    return ScoredPrediction(
        prediction=Prediction(case_id=case.id, method="m", suspects=["x" * 12] * 3, seconds=2.0),
        split=case.split,
        difficulty=difficulty(case),
        rank=rank,
        invalid_suspects=1,
    )


def test_summarize_and_report() -> None:
    results = [
        _scored(_case("a"), 1),
        _scored(_case("b"), 3),
        _scored(_case("c", "test", 5000), None),
    ]
    stats = summarize(results)
    assert stats[("dev", "all")].top_k == {1: 1, 3: 2, 10: 2}
    assert stats[("test", "far")].top_k == {1: 0, 3: 0, 10: 0}
    assert stats[("all", "all")].n == 3
    report = format_report("demo", results)
    assert "dev   all             2    50.0%" in report
    assert "test  far             1     0.0%" in report


def test_compare() -> None:
    a = [_scored(_case("x"), 1), _scored(_case("y"), None)]
    b = [_scored(_case("x"), 2), _scored(_case("y"), 1)]
    text = format_compare("A", a, "B", b)
    assert "Only A at rank 1: x" in text
    assert "Only B at rank 1: y" in text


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


@dataclass
class PricedMethod:
    """Costs a fixed amount per case."""

    cost: float
    name: str = "priced"

    def predict(self, case: Case, tools: GitTools) -> Prediction:
        return Prediction(case_id=case.id, method=self.name, cost_usd=self.cost)


def test_run_eval_stops_at_budget(fake_kernel: FakeKernel, real_case: Case, tmp_path: Path) -> None:
    cases = [real_case.model_copy(update={"id": f"case{i}"}) for i in range(5)]
    run_dir = tmp_path / "run"
    # One worker, $0.40 per case, $1.00 budget: cases start at $0, $0.40, $0.80. Then stop.
    results = run_eval(
        PricedMethod(0.40), cases, fake_kernel.path, run_dir, workers=1, budget_usd=1.0
    )
    assert len(results) == 3
    # Resuming with a bigger budget runs only the skipped cases.
    results = run_eval(
        PricedMethod(0.40), cases, fake_kernel.path, run_dir, workers=1, budget_usd=5.0
    )
    assert sorted(r.prediction.case_id for r in results) == [f"case{i}" for i in range(5)]
