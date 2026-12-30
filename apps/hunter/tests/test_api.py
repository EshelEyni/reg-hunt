"""Tests for the endpoints the dashboard needs: scores."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from apps.hunter import api as hunter_api
from apps.hunter.queue import Hunt, HuntStatus
from apps.hunter.scores import eval_runs, live_scores
from apps.hunter.tests.test_queue import Scripted, _hunter
from conftest import FakeKernel
from libs.agents.tools import GitTools
from libs.data.dataset import Case
from libs.evals.evaluation import run_eval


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
        _hunt(1, "case-1", "claude", 1, 0.10),
        _hunt(2, "case-2", "claude", 3, 0.20),
        _hunt(3, "case-3", "claude", None, 0.05),
        _hunt(4, "case-1", "keyword", None, 0.0),
        _hunt(5, "case-3", "keyword", None, 0.0).model_copy(update={"status": HuntStatus.QUEUED}),
    ]
    scores = {score.method: score for score in live_scores(hunts)}
    claude = scores["claude"]
    assert (claude.hunts, claude.top1, claude.top3) == (3, 1, 2)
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


def test_live_scores_list_the_least_recently_used_method_first() -> None:
    newer = _hunt(1, "case-1", "claude", 1, 0.10).model_copy(
        update={"started_at": datetime(2026, 12, 5, tzinfo=UTC)}
    )
    older = _hunt(2, "case-1", "keyword", None, 0.0).model_copy(
        update={"started_at": datetime(2026, 12, 2, tzinfo=UTC)}
    )
    scores = live_scores([newer, older])
    assert [score.method for score in scores] == ["keyword", "claude"]
    assert scores[1].last_hunt_at == datetime(2026, 12, 5, tzinfo=UTC)
