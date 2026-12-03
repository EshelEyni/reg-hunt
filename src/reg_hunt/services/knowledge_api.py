"""The knowledge service: search over past bugs (RAG).

Run: uv run reg-hunt serve knowledge
"""

from datetime import datetime

from fastapi import FastAPI
from pydantic import BaseModel, Field

from reg_hunt.dataset import load_cases
from reg_hunt.knowledge import BugIndex, Hit, format_hits, past_bugs
from reg_hunt.services.common import Settings, add_request_logging, get_logger

log = get_logger("knowledge")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=5000)
    k: int = Field(default=5, ge=1, le=20)
    before: datetime | None = None  # Only bugs fixed before this moment.
    exclude: list[str] = Field(default_factory=list)  # Bug ids to leave out.


class SearchResponse(BaseModel):
    hits: list[Hit]
    text: str  # The same results, written for the agent.


def create_app(index: BugIndex) -> FastAPI:
    app = FastAPI(title="reg-hunt knowledge")
    add_request_logging(app, log)

    @app.get("/healthz")
    def health() -> dict[str, object]:
        return {"ok": True, "bugs": len(index.bugs)}

    @app.post("/search")
    def search(request: SearchRequest) -> SearchResponse:
        hits = index.search(request.query, request.k, request.before, request.exclude)
        return SearchResponse(hits=hits, text=format_hits(hits))

    return app


def app_from_env() -> FastAPI:
    settings = Settings.from_env()
    bugs = past_bugs(load_cases(settings.dataset))
    log.info("index built", extra={"fields": {"bugs": len(bugs)}})
    return create_app(BugIndex(bugs))
