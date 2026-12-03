"""A full record of one agent run: every turn, every tool call, every token.

A score says whether the agent was right. A trace says why. Each turn records what
Claude thought and said, which tools it called with what input, what the tools
returned, how many tokens the turn used, and what it cost. Traces are saved as one
JSON file per case, next to the run's predictions.
"""

from pathlib import Path

from pydantic import BaseModel, Field


class ToolCall(BaseModel):
    id: str
    name: str
    input: dict[str, object]
    output: str = ""
    is_error: bool = False
    seconds: float = 0.0


class Turn(BaseModel):
    """One request to the model and everything that came back from it."""

    number: int
    model: str  # The model that answered. It differs from the requested one on a fallback.
    stop_reason: str | None = None
    thinking: str = ""  # Claude's visible reasoning, when the API returns it.
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)  # Messages we sent back, like a nudge.
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0  # Time spent waiting for the model.


class Trace(BaseModel):
    case_id: str
    method: str
    model: str
    system_prompt: str
    first_message: str
    turns: list[Turn] = Field(default_factory=list)
    answer: dict[str, object] | None = None  # The submitted answer, as Claude sent it.
    error: str | None = None

    @property
    def cost_usd(self) -> float:
        return sum(turn.cost_usd for turn in self.turns)


def trace_path(run_dir: Path, case_id: str) -> Path:
    return run_dir / "traces" / f"{case_id}.json"


def save_trace(trace: Trace, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(trace.model_dump_json(indent=2), encoding="utf-8")


def load_trace(path: Path) -> Trace:
    return Trace.model_validate_json(path.read_text(encoding="utf-8"))


def format_trace(trace: Trace, max_output_lines: int = 15, show_prompt: bool = False) -> str:
    """A readable view of a trace. Long tool outputs are cut to their first lines."""
    lines = [f"Case {trace.case_id}   method {trace.method}   model {trace.model}"]
    if show_prompt:
        lines += ["", "== System prompt ==", trace.system_prompt.rstrip()]
    lines += ["", "== First message ==", trace.first_message.rstrip()]
    for turn in trace.turns:
        tokens = (
            f"in {turn.input_tokens}, out {turn.output_tokens}, "
            f"cache write {turn.cache_write_tokens}, cache read {turn.cache_read_tokens}"
        )
        lines += [
            "",
            f"== Turn {turn.number}   {turn.model}   stop: {turn.stop_reason}"
            f"   {turn.seconds:.1f}s   ${turn.cost_usd:.4f} ==",
            f"tokens: {tokens}",
        ]
        if turn.thinking:
            lines += ["-- thinking --", turn.thinking.rstrip()]
        if turn.text:
            lines += ["-- text --", turn.text.rstrip()]
        for call in turn.tool_calls:
            flag = "  ERROR" if call.is_error else ""
            lines.append(f"-> {call.name}({_arguments(call.input)}){flag}")
            if call.output:
                lines += _indent(_cut(call.output, max_output_lines))
        lines += [f"[sent back] {note}" for note in turn.notes]
    lines += [""]
    if trace.answer is not None:
        lines += ["== Answer ==", _arguments(trace.answer)]
    if trace.error:
        lines += [f"== Error: {trace.error} =="]
    total_tools = sum(len(turn.tool_calls) for turn in trace.turns)
    lines.append(
        f"Total: {len(trace.turns)} turns, {total_tools} tool calls, ${trace.cost_usd:.4f}"
    )
    return "\n".join(lines)


def _arguments(values: dict[str, object]) -> str:
    return ", ".join(f"{key}={value!r}" for key, value in values.items())


def _cut(text: str, max_lines: int) -> str:
    lines = text.rstrip().splitlines()
    if len(lines) <= max_lines:
        return "\n".join(lines)
    return "\n".join([*lines[:max_lines], f"... ({len(lines) - max_lines} more lines)"])


def _indent(text: str) -> list[str]:
    return [f"   {line}" for line in text.splitlines()]
