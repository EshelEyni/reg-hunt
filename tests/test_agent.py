"""Tests for the agent loop, using a scripted fake Claude. No API calls, no cost."""

from types import SimpleNamespace
from typing import Any

import pytest

from reg_hunt.agent import SUBMIT_TOOL, TOOL_DEFINITIONS, ClaudeAgent, Usage
from reg_hunt.dataset import Case
from reg_hunt.git import run_git
from reg_hunt.tools import GitTools
from tests.conftest import FakeKernel
from tests.test_evaluation import _case


def _usage(fresh: int = 1000, output: int = 100, written: int = 0, read: int = 0) -> Any:
    return SimpleNamespace(
        input_tokens=fresh,
        output_tokens=output,
        cache_creation_input_tokens=written,
        cache_read_input_tokens=read,
    )


def _tool(name: str, arguments: dict[str, Any], block_id: str = "t1") -> Any:
    return SimpleNamespace(type="tool_use", id=block_id, name=name, input=arguments)


def _response(*blocks: Any, stop: str = "tool_use", usage: Any = None, **extra: Any) -> Any:
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop,
        model="claude-opus-5-5",
        usage=usage or _usage(),
        **extra,
    )


def _text(text: str) -> Any:
    return SimpleNamespace(type="text", text=text)


class FakeClaude:
    """Returns scripted responses in order and records every request."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


def _agent(fake: FakeClaude, **settings: Any) -> ClaudeAgent:
    return ClaudeAgent(client_factory=lambda: fake, **settings)


@pytest.fixture
def setup(fake_kernel: FakeKernel) -> tuple[Case, GitTools, FakeKernel]:
    shas = fake_kernel.shas
    base = run_git(fake_kernel.path, "rev-parse", f"{shas['fix_rx']}^").strip()
    case = _case(shas["fix_rx"][:12], base_sha=base, culprit_sha=shas["add_rx"])
    return case, GitTools(fake_kernel.path, base), fake_kernel


def _submit(suspects: list[str], confidence: float = 0.8, block_id: str = "s1") -> Any:
    arguments = {"suspects": suspects, "reasoning": "It added the line.", "confidence": confidence}
    return _tool(SUBMIT_TOOL, arguments, block_id)


def test_tool_calls_then_answer(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, kernel = setup
    culprit = kernel.shas["add_rx"][:12]
    fake = FakeClaude(
        [
            _response(
                _tool("git_log", {"code_change": "rx_ring_size"}, "a"),
                _tool("read_file", {"path": "../etc/passwd"}, "b"),
            ),
            _response(_submit([culprit])),
        ]
    )
    prediction = _agent(fake).predict(case, tools)

    assert prediction.error is None
    assert prediction.suspects == [culprit]
    assert prediction.tool_calls == 2
    # Both tool results go back in one message, matched by id, errors flagged.
    results = fake.requests[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b"]
    assert culprit[:7] in results[0]["content"] and results[0]["is_error"] is False
    assert "not a valid path" in results[1]["content"] and results[1]["is_error"] is True


def test_request_settings(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = setup
    fake = FakeClaude([_response(_submit([]))])
    _agent(fake).predict(case, tools)
    request = fake.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["cache_control"] == {"type": "ephemeral"}
    assert request["fallbacks"] == "default"
    assert request["output_config"] == {"effort": "medium"}
    assert "tool_choice" not in request  # Forcing a tool is not allowed on this model.
    assert case.bug_report in request["messages"][0]["content"]


def test_nudges_once_when_claude_stops_without_answer(
    setup: tuple[Case, GitTools, FakeKernel],
) -> None:
    case, tools, _ = setup
    fake = FakeClaude(
        [_response(_text("I think..."), stop="end_turn"), _response(_submit(["abc1234"]))]
    )
    prediction = _agent(fake).predict(case, tools)
    assert prediction.suspects == ["abc1234"]
    assert SUBMIT_TOOL in fake.requests[1]["messages"][-1]["content"]


def test_gives_up_after_second_stop_without_answer(
    setup: tuple[Case, GitTools, FakeKernel],
) -> None:
    case, tools, _ = setup
    fake = FakeClaude([_response(_text("Hmm."), stop="end_turn")] * 2)
    prediction = _agent(fake).predict(case, tools)
    assert prediction.error == "ended without submitting an answer"


def test_refusal(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = setup
    details = SimpleNamespace(category="cyber", explanation="...")
    fake = FakeClaude([_response(stop="refusal", stop_details=details)])
    assert _agent(fake).predict(case, tools).error == "refusal (cyber)"


def test_fallback_is_noted(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = setup
    fallback = SimpleNamespace(type="fallback")
    fake = FakeClaude([_response(fallback, _submit(["abc1234"]))])
    assert "(1 fallback)" in _agent(fake).predict(case, tools).reasoning


def test_invalid_answer(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = setup
    fake = FakeClaude([_response(_submit(["abc1234"], confidence=5.0))])
    assert _agent(fake).predict(case, tools).error == "invalid answer: 1 problems"


def test_turn_limit_warns_then_stops(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = setup
    fake = FakeClaude([_response(_tool("list_files", {"path": "include/linux/mlx5"}))] * 3)
    prediction = _agent(fake, max_turns=3).predict(case, tools)
    assert prediction.error == "turn limit 3 reached"
    warning = fake.requests[2]["messages"][-1]["content"][-1]
    assert warning == {"type": "text", "text": f"Budget almost used up. Call {SUBMIT_TOOL} now."}


def test_cost_limit_stops(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = setup
    expensive = _usage(fresh=1_000_000)  # $4.00 in one turn
    fake = FakeClaude(
        [_response(_tool("list_files", {"path": "include/linux/mlx5"}), usage=expensive)]
    )
    prediction = _agent(fake, max_cost_usd=1.0).predict(case, tools)
    assert prediction.error == "cost limit $1.00 reached"
    assert prediction.cost_usd == pytest.approx(4.0 + 100 * 20 / 1_000_000)


def test_bad_tool_arguments_go_back_as_errors(setup: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = setup
    fake = FakeClaude(
        [
            _response(_tool("git_show", {"commit": "abc1234"}), _tool("nope", {}, "t2")),
            _response(_submit([])),
        ]
    )
    _agent(fake).predict(case, tools)
    results = fake.requests[1]["messages"][-1]["content"]
    assert "Bad arguments for git_show" in results[0]["content"]
    assert results[1]["content"] == "Unknown tool 'nope'."


def test_usage_pricing() -> None:
    usage = Usage()
    usage.add(
        "claude-opus-5-5",
        _usage(fresh=1_000_000, output=1_000_000, written=1_000_000, read=1_000_000),
    )
    # $4 input + $5 cache write + $0.20 cache read + $20 output
    assert usage.cost_usd == pytest.approx(29.20)
    usage.add("claude-opus-5", _usage(fresh=1_000_000, output=0))
    assert usage.cost_usd == pytest.approx(34.20)


def test_every_tool_has_a_valid_schema() -> None:
    names = [tool["name"] for tool in TOOL_DEFINITIONS]
    assert names == [
        "git_log",
        "git_show",
        "git_blame",
        "grep_code",
        "read_file",
        "list_files",
        SUBMIT_TOOL,
    ]
    for tool in TOOL_DEFINITIONS:
        schema = tool["input_schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) <= set(schema["properties"])
