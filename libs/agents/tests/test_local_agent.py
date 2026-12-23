"""Tests for the agent on a local model, using a scripted fake Ollama. No server needed."""

from types import SimpleNamespace
from typing import Any

import pytest

from conftest import FakeKernel
from libs.agents.local_agent import LocalAgent, method_name
from libs.agents.methods import METHODS
from libs.agents.tests.test_agent import _response, _submit, _tool
from libs.agents.tools import GitTools
from libs.data.dataset import Case


class FakeOllama:
    """Like FakeClaude, but serves only `client.messages`, as Ollama does: no beta API."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: Any) -> Any:
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


def _local_usage(fresh: int = 1000, output: int = 100) -> Any:
    """Ollama's usage has no cache fields."""
    return SimpleNamespace(input_tokens=fresh, output_tokens=output)


def _agent(fake: FakeOllama, **settings: Any) -> LocalAgent:
    return LocalAgent(client_factory=lambda: fake, **settings)


def test_request_leaves_out_anthropic_only_fields(
    agent_case: tuple[Case, GitTools, FakeKernel],
) -> None:
    case, tools, _ = agent_case
    fake = FakeOllama([_response(_submit(["abc1234"]), usage=_local_usage())])
    prediction = _agent(fake).predict(case, tools)

    assert prediction.suspects == ["abc1234"]
    request = fake.requests[0]
    assert request["model"] == "gemma4:e4b"
    for name in ("betas", "fallbacks", "cache_control", "output_config"):
        assert name not in request
    assert [tool["name"] for tool in request["tools"]][-1] == "submit_answer"
    assert case.bug_report in request["messages"][0]["content"]


def test_cost_is_zero_and_never_hits_the_limit(
    agent_case: tuple[Case, GitTools, FakeKernel],
) -> None:
    case, tools, _ = agent_case
    huge = _local_usage(fresh=10_000_000, output=1_000_000)
    fake = FakeOllama(
        [
            _response(_tool("list_files", {"path": "include/linux/mlx5"}), usage=huge),
            _response(_submit(["abc1234"]), usage=huge),
        ]
    )
    prediction = _agent(fake, max_cost_usd=0.01, context_tokens=100_000_000).predict(case, tools)

    assert prediction.error is None
    assert prediction.cost_usd == 0.0
    assert prediction.trace is not None
    assert prediction.trace.turns[0].input_tokens == 10_000_000  # Tokens are still counted.
    # No budget warning: the dollar limit never comes close.
    assert all(not turn.notes for turn in prediction.trace.turns)


def test_long_tool_output_is_cut(agent_case: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, kernel = agent_case
    fake = FakeOllama(
        [
            _response(_tool("git_show", {"sha": kernel.shas["add_rx"]}), usage=_local_usage()),
            _response(_submit([]), usage=_local_usage()),
        ]
    )
    _agent(fake, max_tool_chars=50).predict(case, tools)
    result = fake.requests[1]["messages"][-1]["content"][0]
    assert result["content"].endswith("[... output truncated. Ask for less.]")
    assert len(result["content"]) < 50 + 60


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_MODEL", "gemma4:e2b")
    monkeypatch.setenv("LOCAL_MODEL_URL", "http://otherhost:11434")
    monkeypatch.setenv("LOCAL_MAX_TOOL_CHARS", "4000")
    agent = METHODS["local"]()
    assert isinstance(agent, LocalAgent)
    assert agent.name == "local-gemma4-e2b"
    assert agent.model == "gemma4:e2b"
    assert agent.base_url == "http://otherhost:11434"
    assert agent.max_tool_chars == 4000


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("LOCAL_MODEL", "LOCAL_MODEL_URL", "LOCAL_MAX_TOOL_CHARS"):
        monkeypatch.delenv(key, raising=False)
    agent = LocalAgent.from_env()
    assert (agent.name, agent.model) == ("local-gemma4-e4b", "gemma4:e4b")
    assert agent.base_url == "http://localhost:11434"


def test_method_name() -> None:
    assert method_name("gemma4:e4b") == "local-gemma4-e4b"
    assert method_name("Qwen3.5:9B-instruct") == "local-qwen3.5-9b-instruct"


def test_warns_before_the_context_is_full(
    agent_case: tuple[Case, GitTools, FakeKernel],
) -> None:
    case, tools, _ = agent_case
    fake = FakeOllama(
        [
            _response(
                _tool("list_files", {"path": "include/linux/mlx5"}),
                usage=_local_usage(fresh=7_000, output=600),
            ),
            _response(_submit([]), usage=_local_usage()),
        ]
    )
    _agent(fake, context_tokens=10_000).predict(case, tools)
    warning = fake.requests[1]["messages"][-1]["content"][-1]
    assert warning["type"] == "text" and "submit_answer" in warning["text"]


def test_context_counts_cached_input(agent_case: tuple[Case, GitTools, FakeKernel]) -> None:
    """Ollama reports most of the prompt as cache reads, as in a real gemma4 trace."""
    case, tools, _ = agent_case
    cached = SimpleNamespace(
        input_tokens=500,
        output_tokens=500,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=7_000,
    )
    fake = FakeOllama(
        [
            _response(_tool("list_files", {"path": "include/linux/mlx5"}), usage=cached),
            _response(_submit([]), usage=_local_usage()),
        ]
    )
    _agent(fake, context_tokens=10_000).predict(case, tools)
    warning = fake.requests[1]["messages"][-1]["content"][-1]
    assert warning["type"] == "text" and "submit_answer" in warning["text"]


def test_bad_setting_gives_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_MAX_TOOL_CHARS", "8k")
    with pytest.raises(ValueError, match="LOCAL_MAX_TOOL_CHARS must be a whole number"):
        LocalAgent.from_env()
    monkeypatch.setenv("LOCAL_MAX_TOOL_CHARS", "0")
    with pytest.raises(ValueError, match="above 0"):
        LocalAgent.from_env()
