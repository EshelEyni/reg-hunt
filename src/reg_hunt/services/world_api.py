"""The world service: the mock world over HTTP.

Run: uv run reg-hunt serve world

The world changes git refs and its state file, so only one change runs at a time.
"""

import threading
from datetime import datetime
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from reg_hunt.dataset import Case
from reg_hunt.services.common import Settings, add_request_logging, get_logger
from reg_hunt.world.mutations import BugKind
from reg_hunt.world.world import CiRun, PlantedBug, World, WorldCommit

log = get_logger("world")


class TickRequest(BaseModel):
    n: int = Field(default=1, ge=1, le=50)


class PlantRequest(BaseModel):
    kind: BugKind | None = None


class ReportRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    text: str = Field(min_length=10, max_length=20000)


class WorldStatus(BaseModel):
    tick: int
    clock: datetime
    head: str
    root_sha: str
    commits: int
    bugs_planted: int
    bugs_caught: int
    ci_runs: int
    ci_failures: int
    cases: int


def create_app(world: World) -> FastAPI:
    app = FastAPI(title="reg-hunt world")
    add_request_logging(app, log)
    lock = threading.Lock()

    def status() -> WorldStatus:
        state = world.state
        return WorldStatus(
            tick=state.tick,
            clock=state.clock,
            head=state.head,
            root_sha=state.root_sha,
            commits=len(state.commits),
            bugs_planted=len(state.bugs),
            bugs_caught=sum(bug.case_id is not None for bug in state.bugs),
            ci_runs=len(state.runs),
            ci_failures=sum(bool(run.failed_tests) for run in state.runs),
            cases=len(state.cases),
        )

    @app.get("/healthz")
    def health() -> dict[str, Any]:
        return {"ok": True, "tick": world.state.tick}

    @app.get("/status")
    def get_status() -> WorldStatus:
        return status()

    @app.post("/tick")
    def tick(request: TickRequest) -> dict[str, Any]:
        with lock:
            new_cases = [case.id for _ in range(request.n) for case in world.tick()]
        log.info("ticked", extra={"fields": {"ticks": request.n, "new_cases": new_cases}})
        return {"status": status(), "new_cases": new_cases}

    @app.post("/plant")
    def plant(request: PlantRequest) -> PlantedBug:
        with lock:
            bug = world.plant(request.kind)
            world.save()
        if bug is None:
            raise HTTPException(409, "Found no spot for that kind of bug.")
        log.info("planted", extra={"fields": {"kind": bug.kind, "sha": bug.culprit_sha[:12]}})
        return bug

    @app.get("/commits")
    def commits(limit: int = 50) -> list[WorldCommit]:
        return list(reversed(world.state.commits[-limit:]))

    @app.get("/bugs")
    def bugs() -> list[PlantedBug]:
        return world.state.bugs

    @app.get("/runs")
    def runs(limit: int = 50) -> list[CiRun]:
        return list(reversed(world.state.runs[-limit:]))

    @app.get("/cases")
    def cases() -> list[Case]:
        return world.state.cases

    @app.get("/cases/{case_id}")
    def case(case_id: str) -> Case:
        found = world.find_case(case_id)
        if found is None:
            raise HTTPException(404, f"No case {case_id}.")
        return found

    @app.get("/reports")
    def reports() -> list[Case]:
        return world.state.reports

    @app.post("/reports", status_code=201)
    def file_report(request: ReportRequest) -> Case:
        with lock:
            return world.file_report(request.title, request.text)

    return app


def app_from_env() -> FastAPI:
    settings = Settings.from_env()
    if (settings.world_dir / "state.json").exists():
        world = World.load(settings.repo, settings.world_dir)
    else:
        world = World.create(settings.repo, settings.world_dir)
        log.info("created a new world")
    return create_app(world)
