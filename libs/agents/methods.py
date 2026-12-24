"""Every method the CLI and the eval can run, by name."""

from collections.abc import Callable

from libs.agents.agent import Agent
from libs.agents.baselines import KeywordBaseline, RecencyBaseline
from libs.agents.local_agent import LocalAgent
from libs.agents.prediction import Method
from libs.common.common import Settings
from libs.knowledge.search import PastBugsSearch


def claude_rag() -> Agent:
    """The agent plus the past-bugs search, read straight from the cases file."""
    return Agent(name="claude-rag-v1", knowledge=PastBugsSearch(Settings.from_env().dataset))


METHODS: dict[str, Callable[[], Method]] = {
    "recency": RecencyBaseline,
    "keyword": KeywordBaseline,
    "claude": Agent,
    "claude-rag": claude_rag,
    # The same agent on a model served by Ollama. Its name holds the model name.
    "local": LocalAgent.from_env,
}
