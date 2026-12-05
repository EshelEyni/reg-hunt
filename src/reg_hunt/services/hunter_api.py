"""The hunter service: serve the real bug cases, and run the agent on them, over HTTP.

Run: uv run reg-hunt serve hunter
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from reg_hunt.dataset import Case
from reg_hunt.evaluation import DEFAULT_RUNS_DIR
from reg_hunt.methods import METHODS
from reg_hunt.services.common import Settings, add_request_logging, get_logger
from reg_hunt.services.hunter import (
    BudgetExceeded,
    CaseNotFound,
    CasePage,
    DatasetCases,
    Hunt,
    Hunter,
    HuntStore,
)
from reg_hunt.services.scores import EvalRun, MethodScore, eval_runs, live_scores

log = get_logger("hunter")


class HuntRequest(BaseModel):
    case_id: str
    method: str = "claude"


class Budget(BaseModel):
    daily_budget_usd: float
    spent_today_usd: float
    left_usd: float


def create_app(
    hunter: Hunter, cases: DatasetCases | None = None, runs_dir: Path = DEFAULT_RUNS_DIR
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        hunter.start()
        yield
        hunter.stop()

    app = FastAPI(title="reg-hunt hunter", lifespan=lifespan)
    add_request_logging(app, log)

    @app.get("/healthz")
    def health() -> dict[str, Any]:
        return {"ok": True, "hunts": hunter.store.counts()}

    @app.get("/evals")
    def evals() -> list[EvalRun]:
        """Scores of the eval runs saved on disk (`reg-hunt eval run`)."""
        return eval_runs(runs_dir)

    @app.get("/scores")
    def scores() -> list[MethodScore]:
        """How each method did on the hunts run by this service."""
        return live_scores(hunter.store.list(limit=100_000))

    @app.get("/budget")
    def budget() -> Budget:
        spent = hunter.spent_today()
        return Budget(
            daily_budget_usd=hunter.daily_budget_usd,
            spent_today_usd=round(spent, 4),
            left_usd=round(hunter.budget_left(), 4),
        )

    @app.get("/methods")
    def methods() -> list[str]:
        return sorted(hunter.methods)

    @app.post("/hunts", status_code=202)
    def submit(request: HuntRequest) -> Hunt:
        try:
            return hunter.submit(request.case_id, request.method)
        except BudgetExceeded as error:
            raise HTTPException(429, str(error)) from None
        except KeyError as error:
            raise HTTPException(400, str(error)) from None
        except CaseNotFound as error:
            raise HTTPException(404, str(error)) from None

    @app.get("/cases")
    def list_cases(
        split: Literal["dev", "test"] | None = None, q: str = "", limit: int = 50, offset: int = 0
    ) -> CasePage:
        """The real bug cases, newest fix first. Filter by split and by words in the report."""
        if cases is None:
            return CasePage(total=0, cases=[])
        return cases.find(split, q, min(max(limit, 1), 200), max(offset, 0))

    @app.get("/cases/{case_id}")
    def get_case(case_id: str) -> Case:
        try:
            return hunter.cases.get(case_id)
        except CaseNotFound as error:
            raise HTTPException(404, str(error)) from None

    @app.get("/hunts")
    def hunts(limit: int = 100) -> list[Hunt]:
        return hunter.store.list(limit)

    @app.get("/hunts/{hunt_id}")
    def hunt(hunt_id: int) -> Hunt:
        try:
            return hunter.store.get(hunt_id)
        except KeyError:
            raise HTTPException(404, f"No hunt {hunt_id}.") from None

    @app.get("/hunts/{hunt_id}/trace")
    def trace(hunt_id: int) -> dict[str, Any]:
        try:
            saved = hunter.store.trace(hunt_id)
        except KeyError:
            raise HTTPException(404, f"No hunt {hunt_id}.") from None
        if saved is None:
            raise HTTPException(404, f"Hunt {hunt_id} has no trace yet.")
        return saved

    return app


def app_from_env() -> FastAPI:
    settings = Settings.from_env()
    cases = DatasetCases.from_file(settings.dataset)
    hunter = Hunter(
        store=HuntStore(settings.hunter_db),
        cases=cases,
        methods=METHODS,
        repo=settings.repo,
        daily_budget_usd=settings.daily_budget_usd,
        workers=settings.hunt_workers,
    )
    return create_app(hunter, cases, settings.runs_dir)
