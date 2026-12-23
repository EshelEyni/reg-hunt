"""The same agent, on a local model served by Ollama.

Ollama accepts Anthropic's message format, with tool calls, so the agent loop, the git
tools, and the traces stay the same. Only the client and the request change:

- The client points at Ollama, with a long timeout, because a local model is slow.
- The request leaves out what only Anthropic's server supports: betas, fallbacks, and
  cache_control. It also leaves out the effort setting, because each model names its
  levels differently.
- Tokens cost nothing, so the dollar limit never stops a local run.
- Tool output is cut shorter, to fit the model's smaller context. When the conversation
  nears the context length, the agent is told to submit, as it is near a budget. Past the
  context length, Ollama would drop the start of the conversation: the bug report.

Settings come from environment variables: LOCAL_MODEL, LOCAL_MODEL_URL,
LOCAL_MAX_TOOL_CHARS, and LOCAL_CONTEXT_TOKENS (set it to Ollama's context length).
"""

import os
import re
from dataclasses import dataclass
from typing import Any, ClassVar

from reg_hunt.agent import ClaudeAgent
from reg_hunt.trace import Turn

DEFAULT_LOCAL_MODEL = "gemma4:e4b"
DEFAULT_LOCAL_URL = "http://localhost:11434"
DEFAULT_MAX_TOOL_CHARS = 8_000  # About 2,000 tokens. The Claude agent allows 20,000 chars.
DEFAULT_CONTEXT_TOKENS = 32_768  # Start Ollama with OLLAMA_CONTEXT_LENGTH set to the same.
LOCAL_MAX_TOKENS = 8_000
LOCAL_TIMEOUT_SECONDS = 1_800


def _positive_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number <= 0:
        raise ValueError(f"{name} must be a whole number above 0, not {value!r}.")
    return number


def method_name(model: str) -> str:
    """A method name that holds the model name, e.g. local-gemma4-e4b."""
    return "local-" + re.sub(r"[^a-z0-9.]+", "-", model.lower()).strip("-")


@dataclass
class LocalAgent(ClaudeAgent):
    name: str = method_name(DEFAULT_LOCAL_MODEL)
    model: str = DEFAULT_LOCAL_MODEL
    base_url: str = DEFAULT_LOCAL_URL
    max_tool_chars: int = DEFAULT_MAX_TOOL_CHARS
    context_tokens: int = DEFAULT_CONTEXT_TOKENS
    free: ClassVar[bool] = True

    @classmethod
    def from_env(cls) -> "LocalAgent":
        env = os.environ
        model = env.get("LOCAL_MODEL", DEFAULT_LOCAL_MODEL)
        return cls(
            name=method_name(model),
            model=model,
            base_url=env.get("LOCAL_MODEL_URL", DEFAULT_LOCAL_URL),
            max_tool_chars=_positive_int("LOCAL_MAX_TOOL_CHARS", DEFAULT_MAX_TOOL_CHARS),
            context_tokens=_positive_int("LOCAL_CONTEXT_TOKENS", DEFAULT_CONTEXT_TOKENS),
        )

    @property
    def client(self) -> Any:
        if self._client is None:
            if self.client_factory is not None:
                self._client = self.client_factory()
            else:
                import anthropic

                # Ollama needs no key, but the SDK will not start without one.
                self._client = anthropic.Anthropic(
                    base_url=self.base_url,
                    api_key="ollama",
                    max_retries=1,
                    timeout=LOCAL_TIMEOUT_SECONDS,
                )
        return self._client

    def _ask(self, messages: list[dict[str, Any]]) -> Any:
        return self.client.messages.create(
            model=self.model,
            max_tokens=LOCAL_MAX_TOKENS,
            system=self.system_prompt,
            tools=self.tool_definitions,
            messages=messages,
        )

    def _limit_output(self, output: str) -> str:
        if len(output) <= self.max_tool_chars:
            return output
        return output[: self.max_tool_chars] + "\n[... output truncated. Ask for less.]"

    def _context_almost_full(self, turn: Turn) -> bool:
        # The next request holds this turn's input, its output, and the new tool results.
        # Ollama counts most of the input as cache reads, so count every kind of input.
        prompt = turn.input_tokens + turn.cache_read_tokens + turn.cache_write_tokens
        return prompt + turn.output_tokens >= 0.75 * self.context_tokens
