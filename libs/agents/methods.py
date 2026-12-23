"""Every method the CLI and the eval can run, by name."""

from collections.abc import Callable

from libs.agents.agent import Agent
from libs.agents.baselines import KeywordBaseline, RecencyBaseline
from libs.agents.local_agent import LocalAgent
from libs.agents.prediction import Method


def claude_rag() -> Agent:
    """The agent plus the past-bugs search. Needs the knowledge service running."""
    from apps.knowledge.client import KnowledgeClient
    from libs.common.common import Settings

    url = Settings.from_env().knowledge_url
    return Agent(name="claude-rag-v1", knowledge=KnowledgeClient(url))


METHODS: dict[str, Callable[[], Method]] = {
    "recency": RecencyBaseline,
    "keyword": KeywordBaseline,
    "claude": Agent,
    "claude-rag": claude_rag,
    # The same agent on a model served by Ollama. Its name holds the model name.
    "local": LocalAgent.from_env,
}
