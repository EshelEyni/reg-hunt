"""The Claude agent: a hand-written tool-use loop.

Each turn, Claude reads the conversation and either calls tools or submits an answer.
We run the tools, send their output back, and repeat. Two budgets stop runaway cases:
a turn limit and a dollar limit. When either is close, we tell Claude to submit.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import BaseModel, Field, ValidationError

from libs.agents.prediction import Prediction
from libs.agents.tools import GitTools, ToolError
from libs.agents.trace import ToolCall, Trace, Turn
from libs.data.dataset import Case

MODEL = "claude-opus-5-5"
MAX_TOKENS = 16_000

# Dollars per million tokens: input, output, cache read. A cache write costs 1.25x input.
# The fallback model is priced separately, because it bills at its own rates.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50),
}

SYSTEM_PROMPT = """\
You are a regression hunter for the Linux kernel mlx5 network driver (NVIDIA ConnectX).

An engineer reports a bug. Your job: find the commit that introduced it.

The repository is frozen at the moment just before the bug was fixed. Every tool sees
only that past. The commit that fixes the bug does not exist yet, so do not look for it.

How to work:
- Read the report closely. Note the functions, structures, fields, and files it names,
  and the behavior that is wrong.
- Find the code involved, with grep_code and read_file.
- Find when the wrong behavior appeared. Useful moves: git_log with code_change (commits
  that added or removed a piece of code), git_blame on the suspicious lines, and
  git_show to read a candidate commit's full diff.
- The culprit is the commit whose change made the bug possible. That is often not the
  last commit to touch the line: check that a candidate really introduced the problem.
- Use the tools efficiently. Run independent calls in parallel.

When you are done, call submit_answer once. Rank up to 10 suspect commits, most likely
first. Use only commit ids that you saw in tool output. Never make up an id.
"""

SUBMIT_TOOL = "submit_answer"
SEARCH_TOOL = "search_past_bugs"

# Added to the system prompt only when the agent has the past-bugs search.
SEARCH_NOTE = """
You can also call search_past_bugs. It finds past mlx5 bugs with similar reports, and
names the commit that caused each one. Use it early: similar past bugs often point to
the same files, functions, and kinds of mistakes. Past bugs are hints, not answers.
"""

SEARCH_DEFINITION: dict[str, Any] = {
    "name": SEARCH_TOOL,
    "description": (
        "Search past mlx5 bugs (fixed before now) whose reports are similar to a query. "
        "Returns each bug's title, the commit that caused it, and its report."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Words or code names."}},
        "required": ["query"],
        "additionalProperties": False,
    },
}

# Finds past bugs like the query, as text. It also gets the case, to apply the time fence.
Knowledge = Callable[[str, Case], str]


class Answer(BaseModel):
    suspects: list[str] = Field(max_length=10)
    reasoning: str
    confidence: float = Field(ge=0, le=1)


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_STR = {"type": "string"}
_INT = {"type": "integer"}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "git_log",
        "description": (
            "List commits before the fix, newest first, as `<sha> <date> <subject>` lines. "
            "Filters combine. Default path: the whole mlx5 driver."
        ),
        "input_schema": _schema(
            {
                "path": {**_STR, "description": "Only commits touching this file or folder."},
                "message_contains": {**_STR, "description": "Text in the commit message."},
                "code_change": {
                    **_STR,
                    "description": "Exact text that the commit added or removed in the code.",
                },
                "since": {**_STR, "description": "YYYY-MM-DD"},
                "until": {**_STR, "description": "YYYY-MM-DD"},
                "max_count": {**_INT, "description": "At most 100. Default 30."},
                "skip": {**_INT, "description": "Skip this many commits (for paging)."},
            },
            [],
        ),
    },
    {
        "name": "git_show",
        "description": "Show one commit's full message and diff.",
        "input_schema": _schema(
            {
                "sha": {**_STR, "description": "Commit id, 7 to 40 hex characters."},
                "path": {**_STR, "description": "Only show the diff for this path."},
            },
            ["sha"],
        ),
    },
    {
        "name": "git_blame",
        "description": "Show the commit that last changed each line in a range of a file.",
        "input_schema": _schema(
            {"path": _STR, "start_line": _INT, "end_line": _INT},
            ["path", "start_line", "end_line"],
        ),
    },
    {
        "name": "grep_code",
        "description": (
            "Search the code with an extended regular expression. "
            "Returns `path:line:text`. Default path: the whole mlx5 driver."
        ),
        "input_schema": _schema(
            {"pattern": _STR, "path": {**_STR, "description": "Limit to this file or folder."}},
            ["pattern"],
        ),
    },
    {
        "name": "read_file",
        "description": "Read a file with line numbers, at most 500 lines per call.",
        "input_schema": _schema(
            {"path": _STR, "start_line": _INT, "end_line": _INT},
            ["path"],
        ),
    },
    {
        "name": "list_files",
        "description": "List the files and folders inside a folder.",
        "input_schema": _schema({"path": _STR}, ["path"]),
    },
    {
        "name": SUBMIT_TOOL,
        "description": "Submit your final answer. Call this exactly once, at the end.",
        "strict": True,
        "input_schema": _schema(
            {
                "suspects": {
                    "type": "array",
                    "items": _STR,
                    "description": "Up to 10 commit ids, most likely culprit first.",
                },
                "reasoning": {
                    **_STR,
                    "description": "A short explanation of why the first suspect is the culprit.",
                },
                "confidence": {
                    "type": "number",
                    "description": "Your confidence that the first suspect is right, 0 to 1.",
                },
            },
            ["suspects", "reasoning", "confidence"],
        ),
    },
]


@dataclass
class Usage:
    """Token counts and dollar cost across all turns of one case."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    free: bool = False  # A local model: count the tokens, but they cost nothing.

    def add(self, model: str, usage: Any) -> float:
        """Add one response's usage. Returns that response's cost in dollars."""
        # A local server may leave out the cache fields, so read them with a default.
        fresh = getattr(usage, "input_tokens", 0) or 0
        output = getattr(usage, "output_tokens", 0) or 0
        written = getattr(usage, "cache_creation_input_tokens", 0) or 0
        read = getattr(usage, "cache_read_input_tokens", 0) or 0
        if self.free:
            price_in, price_out, price_read = 0.0, 0.0, 0.0
        else:
            price_in, price_out, price_read = PRICES.get(model, PRICES[MODEL])
        self.input_tokens += fresh
        self.output_tokens += output
        self.cache_write_tokens += written
        self.cache_read_tokens += read
        cost = (
            fresh * price_in + written * price_in * 1.25 + read * price_read + output * price_out
        ) / 1_000_000
        self.cost_usd += cost
        return cost


@dataclass
class Agent:
    name: str = "claude-v1"
    model: str = MODEL
    effort: str = "medium"
    max_turns: int = 30
    max_cost_usd: float = 1.00
    client_factory: Callable[[], Any] | None = None
    knowledge: Knowledge | None = None  # The past-bugs search. None: no such tool.
    _client: Any = field(default=None, repr=False)
    # Local models override this: their tokens cost nothing.
    free: ClassVar[bool] = False

    @property
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT + SEARCH_NOTE if self.knowledge else SYSTEM_PROMPT

    @property
    def tool_definitions(self) -> list[dict[str, Any]]:
        if self.knowledge is None:
            return TOOL_DEFINITIONS
        # Keep submit_answer last, after the search tool.
        return [*TOOL_DEFINITIONS[:-1], SEARCH_DEFINITION, TOOL_DEFINITIONS[-1]]

    @property
    def client(self) -> Any:
        if self._client is None:
            if self.client_factory is not None:
                self._client = self.client_factory()
            else:
                import anthropic

                # The SDK retries rate limits and server errors, with growing waits.
                self._client = anthropic.Anthropic(max_retries=4, timeout=300)
        return self._client

    def _ask(self, messages: list[dict[str, Any]]) -> Any:
        """Send the conversation to the model once. Returns its response."""
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=self.system_prompt,
            tools=self.tool_definitions,
            messages=messages,
            output_config={"effort": self.effort},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def _limit_output(self, output: str) -> str:
        """Shorten a tool's output before the model sees it. Claude gets it whole."""
        return output

    def _context_almost_full(self, turn: Turn) -> bool:
        """True when the conversation nears the model's context. Claude's is large enough."""
        return False

    def predict(self, case: Case, tools: GitTools) -> Prediction:
        start = time.perf_counter()
        usage = Usage(free=self.free)
        first_message = _first_message(case)
        messages: list[dict[str, Any]] = [{"role": "user", "content": first_message}]
        trace = Trace(
            case_id=case.id,
            method=self.name,
            model=self.model,
            system_prompt=self.system_prompt,
            first_message=first_message,
        )
        tool_calls = 0
        nudged = False
        fallbacks = 0

        def finish(error: str | None = None, answer: Answer | None = None) -> Prediction:
            note = f" ({fallbacks} fallback)" if fallbacks else ""
            trace.error = error
            return Prediction(
                case_id=case.id,
                method=self.name,
                suspects=answer.suspects if answer else [],
                reasoning=(answer.reasoning if answer else "") + note,
                tool_calls=tool_calls,
                seconds=time.perf_counter() - start,
                cost_usd=usage.cost_usd,
                error=error,
                trace=trace,
            )

        for turn in range(1, self.max_turns + 1):
            asked = time.perf_counter()
            response = self._ask(messages)
            record = _turn_record(turn, response, usage.add(response.model, response.usage))
            record.seconds = time.perf_counter() - asked
            trace.turns.append(record)
            fallbacks += sum(1 for block in response.content if block.type == "fallback")
            # Always append the full content: thinking blocks must be sent back unchanged.
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                details = getattr(response, "stop_details", None)
                category = getattr(details, "category", None)
                return finish(error=f"refusal ({category})")

            tool_uses = [block for block in response.content if block.type == "tool_use"]
            submit = next((b for b in tool_uses if b.name == SUBMIT_TOOL), None)
            if submit is not None:
                trace.answer = dict(submit.input)
                try:
                    return finish(answer=Answer.model_validate(submit.input))
                except ValidationError as error:
                    return finish(error=f"invalid answer: {error.error_count()} problems")

            if not tool_uses:
                if response.stop_reason == "max_tokens":
                    return finish(error="hit max_tokens")
                if nudged:
                    return finish(error="ended without submitting an answer")
                nudged = True
                nudge = f"Call {SUBMIT_TOOL} now with your best answer."
                record.notes.append(nudge)
                messages.append({"role": "user", "content": nudge})
                continue

            results: list[dict[str, Any]] = []
            for block in tool_uses:
                tool_calls += 1
                started = time.perf_counter()
                if block.name == SEARCH_TOOL and self.knowledge is not None:
                    output, is_error = _search(self.knowledge, block.input, case)
                else:
                    output, is_error = _run_tool(tools, block.name, block.input)
                output = self._limit_output(output)
                record.tool_calls.append(
                    ToolCall(
                        id=block.id,
                        name=block.name,
                        input=dict(block.input) if isinstance(block.input, dict) else {},
                        output=output,
                        is_error=is_error,
                        seconds=time.perf_counter() - started,
                    )
                )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": output,
                        "is_error": is_error,
                    }
                )
            if (
                turn >= self.max_turns - 1
                or usage.cost_usd >= 0.8 * self.max_cost_usd
                or self._context_almost_full(record)
            ):
                warning = f"Budget almost used up. Call {SUBMIT_TOOL} now."
                record.notes.append(warning)
                results.append({"type": "text", "text": warning})
            if usage.cost_usd >= self.max_cost_usd:
                return finish(error=f"cost limit ${self.max_cost_usd:.2f} reached")
            messages.append({"role": "user", "content": results})

        return finish(error=f"turn limit {self.max_turns} reached")


def _turn_record(number: int, response: Any, cost_usd: float) -> Turn:
    """What one response said, for the trace. Tool outputs are added after they run."""
    usage = response.usage
    blocks = response.content
    return Turn(
        number=number,
        model=response.model,
        stop_reason=response.stop_reason,
        # Skip empty blocks: when the API hides the thinking text, the block is empty.
        thinking="\n\n".join(
            text for b in blocks if b.type == "thinking" if (text := getattr(b, "thinking", ""))
        ),
        text="\n\n".join(b.text for b in blocks if b.type == "text" and b.text),
        input_tokens=getattr(usage, "input_tokens", 0) or 0,
        output_tokens=getattr(usage, "output_tokens", 0) or 0,
        cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
        cost_usd=cost_usd,
    )


def _search(knowledge: Knowledge, arguments: Any, case: Case) -> tuple[str, bool]:
    """Run the past-bugs search. If the service is down, the agent goes on without it."""
    query = arguments.get("query") if isinstance(arguments, dict) else None
    if not isinstance(query, str) or not query.strip():
        return "search_past_bugs needs a non-empty query.", True
    try:
        return knowledge(query, case), False
    except Exception as error:
        return f"The past-bugs search is not available right now ({error}). Go on without it.", True


def _first_message(case: Case) -> str:
    return (
        f"Bug report:\n\n<report>\n{case.bug_report}\n</report>\n\n"
        "Find the commit that introduced this bug."
    )


def _run_tool(tools: GitTools, name: str, arguments: Any) -> tuple[str, bool]:
    """Run one tool call. Returns (output, is_error). Errors go back to Claude as text."""
    functions: dict[str, Callable[..., str]] = {
        "git_log": tools.git_log,
        "git_show": tools.git_show,
        "git_blame": tools.git_blame,
        "grep_code": tools.grep_code,
        "read_file": tools.read_file,
        "list_files": tools.list_files,
    }
    function = functions.get(name)
    if function is None:
        return f"Unknown tool {name!r}.", True
    if not isinstance(arguments, dict):
        return "Tool input must be a JSON object.", True
    try:
        return function(**arguments), False
    except ToolError as error:
        return str(error), True
    except TypeError as error:
        return f"Bad arguments for {name}: {error}", True
