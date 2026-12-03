"""The hunter service: run the agent on cases, over HTTP.

Run: uv run reg-hunt serve hunter
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from reg_hunt.evaluation import DEFAULT_RUNS_DIR
from reg_hunt.methods import METHODS
from reg_hunt.services.common import ServiceError, Settings, add_request_logging, get_logger
from reg_hunt.services.hunter import BudgetExceeded, Hunt, Hunter, HuntStore, WorldCases
from reg_hunt.services.scores import EvalRun, MethodScore, eval_runs, live_scores

log = get_logger("hunter")


class HuntRequest(BaseModel):
    case_id: str
    method: str = "claude"


class SweepRequest(BaseModel):
    method: str = "claude"


class Budget(BaseModel):
    daily_budget_usd: float
    spent_today_usd: float
    left_usd: float


def create_app(
    hunter: Hunter, world: WorldCases | None = None, runs_dir: Path = DEFAULT_RUNS_DIR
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
        except ServiceError as error:
            raise HTTPException(404, f"Could not get case {request.case_id}: {error}") from None

    @app.post("/hunts/sweep", status_code=202)
    def sweep(request: SweepRequest) -> list[Hunt]:
        """Queue a hunt for every world case that has none yet."""
        if world is None:
            raise HTTPException(400, "No world service is set up.")
        queued = []
        for case_id in world.all_ids():
            if not hunter.store.has_hunt(case_id, request.method):
                try:
                    queued.append(hunter.submit(case_id, request.method))
                except BudgetExceeded as error:
                    if not queued:
                        raise HTTPException(429, str(error)) from None
                    break
        return queued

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
    world = WorldCases(settings.world_url)
    hunter = Hunter(
        store=HuntStore(settings.hunter_db),
        cases=world,
        methods=METHODS,
        repo=settings.repo,
        daily_budget_usd=settings.daily_budget_usd,
        workers=settings.hunt_workers,
    )
    return create_app(hunter, world, settings.runs_dir)
