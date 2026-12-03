"""Tests for the endpoints the dashboard needs: hand-filed reports and scores."""

from pathlib import Path

from fastapi.testclient import TestClient

from reg_hunt.dataset import Case
from reg_hunt.evaluation import run_eval
from reg_hunt.services import hunter_api, world_api
from reg_hunt.services.hunter import Hunt, HuntStatus
from reg_hunt.services.scores import eval_runs, live_scores
from reg_hunt.tools import GitTools
from reg_hunt.world.world import World
from tests.conftest import FakeKernel
from tests.test_services import Scripted, _hunter


def test_file_a_report_by_hand(world: World) -> None:
    client = TestClient(world_api.create_app(world))
    response = client.post(
        "/reports", json={"title": "RX stalls", "text": "Traffic stops after a resize."}
    )
    assert response.status_code == 201
    report = response.json()
    assert report["id"] == "report-001"
    assert report["base_sha"] == world.state.head
    assert report["culprit_sha"] == ""  # No one knows the answer.
    assert client.get("/cases/report-001").json()["bug_report"].startswith("RX stalls\n\n")
    assert [item["id"] for item in client.get("/reports").json()] == ["report-001"]
    assert client.get("/cases").json() == []  # Reports are not scored cases.
    assert client.post("/reports", json={"title": "x", "text": "short"}).status_code == 422
    assert World.load(world.repo, world.folder).state.reports[0].id == "report-001"


def test_eval_runs_summary(agent_case: tuple[Case, GitTools, FakeKernel], tmp_path: Path) -> None:
    case, _, kernel = agent_case
    run_eval(Scripted([case.culprit_sha[:12]]), [case], kernel.path, tmp_path / "good", workers=1)
    (tmp_path / "empty").mkdir()
    runs = eval_runs(tmp_path)
    assert [run.name for run in runs] == ["good"]
    score = runs[0].splits["dev"]
    assert (score.n, score.top1, score.top3) == (1, 1.0, 1.0)
    assert score.cost_per_case == 0.10
    assert 0 < score.top1_low < 1 and score.top1_high == 1.0


def _hunt(hunt_id: int, case_id: str, method: str, rank: int | None, cost: float) -> Hunt:
    return Hunt(
        id=hunt_id,
        case_id=case_id,
        method=method,
        status=HuntStatus.DONE,
        created_at="2026-12-01T00:00:00Z",  # type: ignore[arg-type]
        rank=rank,
        cost_usd=cost,
    )


def test_live_scores() -> None:
    hunts = [
        _hunt(1, "world-001", "claude", 1, 0.10),
        _hunt(2, "world-002", "claude", 3, 0.20),
        _hunt(3, "report-001", "claude", None, 0.05),
        _hunt(4, "world-001", "keyword", None, 0.0),
        _hunt(5, "world-003", "keyword", None, 0.0).model_copy(
            update={"status": HuntStatus.QUEUED}
        ),
    ]
    scores = {score.method: score for score in live_scores(hunts)}
    claude = scores["claude"]
    assert (claude.hunts, claude.top1, claude.top3, claude.unscored) == (2, 1, 2, 1)
    assert claude.cost_usd == 0.35
    assert scores["keyword"].hunts == 1  # The queued hunt is not counted.


def test_hunter_score_endpoints(
    agent_case: tuple[Case, GitTools, FakeKernel], tmp_path: Path
) -> None:
    case, _, kernel = agent_case
    hunter = _hunter(case, kernel.path, Scripted([case.culprit_sha[:12]]))
    hunter.submit(case.id, "scripted")
    hunter.run_one()
    client = TestClient(hunter_api.create_app(hunter, runs_dir=tmp_path))
    assert client.get("/evals").json() == []
    assert client.get("/scores").json()[0]["top1"] == 1
