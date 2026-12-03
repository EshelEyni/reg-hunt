"""Every method the CLI and the eval can run, by name."""

from collections.abc import Callable

from reg_hunt.agent import ClaudeAgent
from reg_hunt.baseline import KeywordBaseline, RecencyBaseline
from reg_hunt.prediction import Method

METHODS: dict[str, Callable[[], Method]] = {
    "recency": RecencyBaseline,
    "keyword": KeywordBaseline,
    "claude": ClaudeAgent,
}
