"""Tests for agent traces: what gets recorded, where it is saved, and how it is shown."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.cli.main import main
from conftest import FakeKernel
from libs.agents.tests.test_agent import (
    FakeClaude,
    _agent,
    _response,
    _submit,
    _text,
    _tool,
    _usage,
)
from libs.agents.tools import GitTools
from libs.agents.trace import ToolCall, Trace, Turn, format_trace, load_trace, trace_path
from libs.data.dataset import Case
from libs.evals.evaluation import run_eval


def _two_turn_fake(culprit: str) -> FakeClaude:
    thinking = SimpleNamespace(type="thinking", thinking="Look for who added rx_ring_size.")
    return FakeClaude(
        [
            _response(
                thinking,
                _text("Searching the history."),
                _tool("git_log", {"code_change": "rx_ring_size"}, "a"),
                _tool("read_file", {"path": "../etc/passwd"}, "b"),
                usage=_usage(fresh=1000, output=200, written=500),
            ),
            _response(_submit([culprit]), usage=_usage(fresh=100, output=50, read=1500)),
        ]
    )


def test_agent_records_every_turn(agent_case: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, kernel = agent_case
    culprit = kernel.shas["add_rx"][:12]
    prediction = _agent(_two_turn_fake(culprit)).predict(case, tools)
    trace = prediction.trace

    assert trace is not None
    assert trace.case_id == case.id
    assert case.bug_report in trace.first_message
    first, second = trace.turns
    assert first.thinking == "Look for who added rx_ring_size."
    assert first.text == "Searching the history."
    assert [call.name for call in first.tool_calls] == ["git_log", "read_file"]
    assert culprit[:7] in first.tool_calls[0].output
    assert first.tool_calls[1].is_error
    assert (first.input_tokens, first.output_tokens, first.cache_write_tokens) == (1000, 200, 500)
    assert second.cache_read_tokens == 1500
    assert trace.answer is not None and trace.answer["suspects"] == [culprit]
    # The per-turn costs add up to the prediction's cost.
    assert trace.cost_usd == pytest.approx(prediction.cost_usd)


def test_trace_records_nudges_and_errors(agent_case: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = agent_case
    fake = FakeClaude([_response(_text("Hmm."), stop="end_turn")] * 2)
    trace = _agent(fake).predict(case, tools).trace
    assert trace is not None
    assert trace.turns[0].notes == ["Call submit_answer now with your best answer."]
    assert trace.error == "ended without submitting an answer"


def test_run_eval_saves_traces_apart_from_predictions(
    agent_case: tuple[Case, GitTools, FakeKernel], tmp_path: Path
) -> None:
    case, _, kernel = agent_case
    agent = _agent(_two_turn_fake(kernel.shas["add_rx"][:12]))
    run_dir = tmp_path / "run"
    run_eval(agent, [case], kernel.path, run_dir, workers=1)

    saved = load_trace(trace_path(run_dir, case.id))
    assert len(saved.turns) == 2
    # The predictions file stays small: one line per case, without the trace.
    line = (run_dir / "predictions.jsonl").read_text(encoding="utf-8")
    assert '"trace"' not in line


def _small_trace() -> Trace:
    long_output = "\n".join(f"line {n}" for n in range(1, 31))
    call = ToolCall(id="a", name="grep_code", input={"pattern": "foo"}, output=long_output)
    turn = Turn(number=1, model="claude-opus-5-5", tool_calls=[call], cost_usd=0.01)
    return Trace(
        case_id="abc123",
        method="claude-v1",
        model="claude-opus-5-5",
        system_prompt="You are a regression hunter.",
        first_message="Bug report: ...",
        turns=[turn],
        answer={"suspects": ["deadbeef"]},
    )


def test_format_trace_cuts_long_outputs() -> None:
    text = format_trace(_small_trace(), max_output_lines=5)
    assert "-> grep_code(pattern='foo')" in text
    assert "   line 5" in text and "line 6" not in text
    assert "... (25 more lines)" in text
    assert "You are a regression hunter." not in text
    assert "Total: 1 turns, 1 tool calls, $0.0100" in text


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


def test_hidden_thinking_leaves_no_blank_text(
    agent_case: tuple[Case, GitTools, FakeKernel],
) -> None:
    case, tools, _ = agent_case
    hidden = SimpleNamespace(type="thinking", thinking="")  # The API can hide the thinking text.
    fake = FakeClaude([_response(hidden, hidden, _submit([]))])
    trace = _agent(fake).predict(case, tools).trace
    assert trace is not None
    assert trace.turns[0].thinking == "" and trace.turns[0].text == ""
