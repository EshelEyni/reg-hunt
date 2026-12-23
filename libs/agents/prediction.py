"""The shared output format for every method: baselines and agents alike."""

from typing import Protocol

from pydantic import BaseModel, Field

from libs.agents.tools import GitTools
from libs.agents.trace import Trace
from libs.data.dataset import Case


class Prediction(BaseModel):
    """A method's answer for one case: suspect commits, most likely first."""

    case_id: str
    method: str
    suspects: list[str] = Field(default_factory=list)  # Commit ids (full or abbreviated).
    reasoning: str = ""
    tool_calls: int = 0
    seconds: float = 0.0
    cost_usd: float = 0.0
    error: str | None = None
    # The agent's full record. Saved to its own file, so it is left out of the JSON line.
    trace: Trace | None = Field(default=None, exclude=True)


class Method(Protocol):
    """Anything that can look at a case through the fenced tools and name suspects."""

    name: str

    def predict(self, case: Case, tools: GitTools) -> Prediction: ...


def answer_rank(suspects: list[str], culprit_sha: str) -> int | None:
    """The 1-based position of the culprit among the suspects, or None if it is missing.

    Suspects may be abbreviated commit ids, so a suspect matches if the culprit's full
    sha starts with it. Ids shorter than 7 characters never match.
    """
    for position, suspect in enumerate(suspects, start=1):
        suspect = suspect.strip().lower()
        if len(suspect) >= 7 and culprit_sha.lower().startswith(suspect):
            return position
    return None


def parse_log(output: str) -> list[str]:
    """Pull the commit ids out of `GitTools.git_log` output (`<sha> <date> <subject>`)."""
    if output == "No commits match.":
        return []
    return [line.split(" ", 1)[0] for line in output.splitlines() if line.strip()]
