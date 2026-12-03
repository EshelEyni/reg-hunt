"""Tests for the agent's git tools. Most of them check the time fence."""

import pytest

from reg_hunt.git import run_git
from reg_hunt.tools import GitTools, ToolError
from tests.conftest import MLX5_FILE, MLX5_HEADER, FakeKernel

FUTURE = ["fix_rx", "fix_two"]
FUTURE_TEXT = ["Fix RX ring overflow", "Fix max ports", "512", "MLX5_MAX_PORTS 8"]


@pytest.fixture
def tools(fake_kernel: FakeKernel) -> GitTools:
    """Tools fenced at the parent of `fix_rx`: the moment just before the fix."""
    base = run_git(fake_kernel.path, "rev-parse", f"{fake_kernel.shas['fix_rx']}^").strip()
    return GitTools(repo=fake_kernel.path, base_sha=base)


class TestGitLog:
    def test_lists_only_the_past(self, tools: GitTools, fake_kernel: FakeKernel) -> None:
        out = tools.git_log()
        assert "net/mlx5e: Add RX ring size" in out
        assert "net/mlx5: Add max ports define" in out
        assert "Fix" not in out

    def test_message_filter(self, tools: GitTools) -> None:
        assert "Add max ports" in tools.git_log(message_contains="MAX PORTS")
        assert tools.git_log(message_contains="overflow") == "No commits match."

    def test_code_change_filter(self, tools: GitTools) -> None:
        out = tools.git_log(code_change="rx_ring_size")
        assert "Add RX ring size" in out
        assert "Add max ports" not in out

    def test_bad_date(self, tools: GitTools) -> None:
        with pytest.raises(ToolError, match="not a date"):
            tools.git_log(since="last week")


class TestGitShow:
    def test_shows_a_past_commit(self, tools: GitTools, fake_kernel: FakeKernel) -> None:
        out = tools.git_show(fake_kernel.shas["add_rx"][:8])
        assert "net/mlx5e: Add RX ring size" in out
        assert "+int rx_ring_size = 1024;" in out

    @pytest.mark.parametrize("name", FUTURE)
    def test_refuses_future_commits(
        self, tools: GitTools, fake_kernel: FakeKernel, name: str
    ) -> None:
        with pytest.raises(ToolError, match="Unknown commit"):
            tools.git_show(fake_kernel.shas[name])

    def test_future_and_missing_commits_look_the_same(
        self, tools: GitTools, fake_kernel: FakeKernel
    ) -> None:
        sha = fake_kernel.shas["fix_rx"][:12]
        with pytest.raises(ToolError) as future:
            tools.git_show(sha)
        with pytest.raises(ToolError) as missing:
            tools.git_show("abcdef123456")
        assert str(future.value).replace(sha, "X") == str(missing.value).replace(
            "abcdef123456", "X"
        )

    @pytest.mark.parametrize(
        "trick", ["HEAD", "master", "master~1", ":/Fix", "HEAD@{0}", "--all", "-p", "abc"]
    )
    def test_refuses_revision_tricks(self, tools: GitTools, trick: str) -> None:
        with pytest.raises(ToolError, match="not a commit id"):
            tools.git_show(trick)


class TestReadFile:
    def test_reads_the_file_as_it_was(self, tools: GitTools) -> None:
        out = tools.read_file(MLX5_FILE)
        assert "1  int rx_ring_size = 1024;" in out
        assert "512" not in out

    def test_missing_file(self, tools: GitTools) -> None:
        with pytest.raises(ToolError):
            tools.read_file("drivers/net/ethernet/mellanox/mlx5/core/nope.c")

    @pytest.mark.parametrize("path", ["../secret", "/etc/passwd", "-rf", "HEAD:README", ""])
    def test_refuses_bad_paths(self, tools: GitTools, path: str) -> None:
        with pytest.raises(ToolError, match="not a valid path"):
            tools.read_file(path)


class TestGrepCode:
    def test_finds_code_as_it_was(self, tools: GitTools) -> None:
        assert tools.grep_code("rx_ring_size") == f"{MLX5_FILE}:1:int rx_ring_size = 1024;"

    def test_no_matches(self, tools: GitTools) -> None:
        assert tools.grep_code("= 512") == "No matches."

    def test_pattern_cannot_be_an_option(self, tools: GitTools) -> None:
        assert tools.grep_code("--all-match") == "No matches."


def test_blame_points_to_the_past(tools: GitTools, fake_kernel: FakeKernel) -> None:
    out = tools.git_blame(MLX5_HEADER, 1, 1)
    assert fake_kernel.shas["add_header"][:12] in out
    assert "MLX5_MAX_PORTS 4" in out


def test_list_files(tools: GitTools) -> None:
    assert tools.list_files("drivers/net/ethernet/mellanox/mlx5/core") == "en_main.c"


def test_no_tool_output_mentions_the_future(tools: GitTools, fake_kernel: FakeKernel) -> None:
    """Sweep every tool with ordinary calls and look for any trace of the future."""
    outputs = [
        tools.git_log(),
        tools.git_log(path=MLX5_FILE),
        tools.git_log(message_contains="mlx5"),
        tools.git_log(code_change="MLX5_MAX_PORTS"),
        tools.git_show(fake_kernel.shas["add_rx"]),
        tools.git_show(fake_kernel.shas["add_header"]),
        tools.git_blame(MLX5_FILE, 1, 1),
        tools.git_blame(MLX5_HEADER, 1, 1),
        tools.grep_code("."),
        tools.read_file(MLX5_FILE),
        tools.read_file(MLX5_HEADER),
        tools.list_files("include/linux/mlx5"),
    ]
    text = "\n".join(outputs)
    for name in FUTURE:
        assert fake_kernel.shas[name][:7] not in text
    for phrase in FUTURE_TEXT:
        assert phrase not in text
