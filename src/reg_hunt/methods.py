"""Every method the CLI and the eval can run, by name."""

from collections.abc import Callable

from reg_hunt.agent import ClaudeAgent
from reg_hunt.baseline import KeywordBaseline, RecencyBaseline
from reg_hunt.prediction import Method


def claude_rag() -> ClaudeAgent:
    """The agent plus the past-bugs search. Needs the knowledge service running."""
    from reg_hunt.services.common import Settings
    from reg_hunt.services.knowledge_client import KnowledgeClient

    url = Settings.from_env().knowledge_url
    return ClaudeAgent(name="claude-rag-v1", knowledge=KnowledgeClient(url))


METHODS: dict[str, Callable[[], Method]] = {
    "recency": RecencyBaseline,
    "keyword": KeywordBaseline,
    "claude": ClaudeAgent,
    "claude-rag": claude_rag,
}
