"""Call the knowledge service from the agent."""

from libs.common.common import call_service
from libs.data.dataset import Case


class KnowledgeClient:
    def __init__(self, url: str, k: int = 5) -> None:
        self.url = url.rstrip("/")
        self.k = k

    def __call__(self, query: str, case: Case) -> str:
        """Past bugs like the query, fixed before the case's starting point, as text."""
        body = {
            "query": query,
            "k": self.k,
            "before": case.fix_date.isoformat(),  # The time fence.
            "exclude": [case.id],
        }
        # Few attempts: the agent is waiting, and it can go on without the search.
        result = call_service("POST", f"{self.url}/search", json_body=body, attempts=2)
        return str(result["text"])
