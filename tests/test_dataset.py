from datetime import UTC, datetime
from pathlib import Path

import pytest

from reg_hunt.cli import main
from reg_hunt.dataset import (
    DropReason,
    build_cases,
    load_cases,
    make_bug_report,
    report_leaks_culprit,
    save_cases,
)
from reg_hunt.git import run_git
from reg_hunt.kernel import Commit
from tests.conftest import MLX5_FILE, MLX5_HEADER, FakeKernel, _commit


def _make_commit(subject: str, body: str) -> Commit:
    date = datetime(2025, 1, 1, tzinfo=UTC)
    return Commit(sha="0" * 40, author_date=date, commit_date=date, subject=subject, body=body)


class TestMakeBugReport:
    def test_removes_trailers(self) -> None:
        fix = _make_commit(
            "net/mlx5e: Fix crash",
            "The driver crashes on unload.\n\n"
            'Fixes: 1a2b3c4d5e6f ("net/mlx5e: Add thing")\n'
            "Signed-off-by: Dev <dev@example.com>\n"
            "Reviewed-by: Other Dev <other@example.com>\n"
            "Link: https://lore.kernel.org/some-thread\n",
        )
        assert make_bug_report(fix) == "net/mlx5e: Fix crash\n\nThe driver crashes on unload."

    def test_redacts_commit_hashes(self) -> None:
        fix = _make_commit("net/mlx5: Fix leak", "Since commit 9d608a40c2d4 the memory leaks.")
        assert "Since commit <commit> the memory leaks." in make_bug_report(fix)

    def test_keeps_words_made_of_hex_letters(self) -> None:
        fix = _make_commit("net/mlx5: Fix", "The code added a decade of debt.")
        assert "The code added a decade of debt." in make_bug_report(fix)

    def test_keeps_hex_register_values(self) -> None:
        fix = _make_commit("net/mlx5: Fix", "Write 0x1234abcd to the register.")
        assert "0x1234abcd" in make_bug_report(fix)


def test_report_leaks_culprit_ignores_case() -> None:
    report = 'Commit <commit> ("NET/MLX5: Add thing") broke it.'
    assert report_leaks_culprit(report, "net/mlx5: Add thing")
    assert not report_leaks_culprit("Something else broke it.", "net/mlx5: Add thing")


@pytest.fixture
def dataset_kernel(fake_kernel: FakeKernel) -> FakeKernel:
    """The fake kernel plus one fix commit for each reason to drop a case."""
    repo, shas = fake_kernel.path, fake_kernel.shas

    # A commit on a side branch: it exists, but it is not in master's history.
    run_git(repo, "checkout", "-q", "-b", "side")
    shas["side"] = _commit(
        repo, MLX5_FILE, "side\n", "net/mlx5: Side branch work\n", "2025-05-15T10:00:00+00:00"
    )
    run_git(repo, "checkout", "-q", "master")

    shas["fix_outside"] = _commit(
        repo,
        MLX5_FILE,
        "v3\n",
        f'net/mlx5: Fix ice interaction\n\nFixes: {shas["other_driver"][:12]} ("ice: Old bug")\n',
        "2025-06-01T10:00:00+00:00",
    )
    shas["fix_unknown"] = _commit(
        repo,
        MLX5_FILE,
        "v4\n",
        'net/mlx5: Fix typo sha\n\nFixes: deadbeef1234 ("net/mlx5: Does not exist")\n',
        "2025-07-01T10:00:00+00:00",
    )
    shas["fix_side"] = _commit(
        repo,
        MLX5_FILE,
        "v5\n",
        f'net/mlx5: Fix side work\n\nFixes: {shas["side"][:12]} ("net/mlx5: Side branch work")\n',
        "2025-07-15T10:00:00+00:00",
    )
    shas["fix_leak"] = _commit(
        repo,
        MLX5_HEADER,
        "#define MLX5_MAX_PORTS 16\n",
        "net/mlx5: Fix port limit\n\n"
        f'Commit {shas["add_header"][:12]} ("net/mlx5: Add max ports define") set it too low.\n\n'
        f'Fixes: {shas["add_header"][:12]} ("net/mlx5: Add max ports define")\n',
        "2025-08-01T10:00:00+00:00",
    )
    shas["fix_late"] = _commit(
        repo,
        MLX5_HEADER,
        "#define MLX5_MAX_PORTS 32\n",
        "net/mlx5: Fix port count on big systems\n\n"
        "Large systems report the wrong number of ports.\n\n"
        f'Fixes: {shas["add_header"][:12]} ("net/mlx5: Add max ports define")\n',
        "2026-08-01T10:00:00+00:00",
    )
    return fake_kernel


def test_build_cases_funnel(dataset_kernel: FakeKernel) -> None:
    result = build_cases(dataset_kernel.path)
    assert result.candidates == 7
    assert result.funnel[DropReason.MULTIPLE_FIXES] == 1
    assert result.funnel[DropReason.CULPRIT_OUTSIDE_MLX5] == 1
    assert result.funnel[DropReason.CULPRIT_UNKNOWN] == 1
    assert result.funnel[DropReason.CULPRIT_NOT_BEFORE_FIX] == 1
    assert result.funnel[DropReason.REPORT_LEAKS_CULPRIT] == 1
    assert result.funnel["kept"] == 2


def test_build_cases_kept_cases(dataset_kernel: FakeKernel) -> None:
    shas = dataset_kernel.shas
    cases = {case.fix_sha: case for case in build_cases(dataset_kernel.path).cases}

    early = cases[shas["fix_rx"]]
    assert early.split == "dev"
    assert early.culprit_sha == shas["add_rx"]
    assert early.culprit_subject == "net/mlx5e: Add RX ring size"
    assert early.base_sha == shas["other_driver"]  # the parent of the fix
    assert early.mlx5_commits_between == 1  # add_header
    assert "Fixes:" not in early.bug_report
    assert "Signed-off-by" not in early.bug_report

    late = cases[shas["fix_late"]]
    assert late.split == "test"
    assert late.culprit_sha == shas["add_header"]
    assert late.mlx5_commits_between == 6  # every mlx5 commit after add_header


def test_save_and_load_round_trip(dataset_kernel: FakeKernel, tmp_path: Path) -> None:
    cases = build_cases(dataset_kernel.path).cases
    path = tmp_path / "cases.jsonl"
    save_cases(cases, path)
    assert load_cases(path) == cases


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
