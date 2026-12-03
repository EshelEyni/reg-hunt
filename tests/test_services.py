"""Tests for the world and hunter services, and for calls between services."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from reg_hunt.dataset import Case
from reg_hunt.prediction import Prediction
from reg_hunt.services import hunter_api, world_api
from reg_hunt.services.common import ServiceError, call_service
from reg_hunt.services.hunter import Hunter, HuntStatus, HuntStore
from reg_hunt.tools import GitTools
from reg_hunt.world.world import World
from tests.conftest import FakeKernel
from tests.test_agent import FakeClaude, _agent, _response, _submit, _tool

# -- Calls between services ----------------------------------------------------------


def _transport(statuses: list[int]) -> tuple[httpx.MockTransport, list[int]]:
    seen: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        status = statuses[len(seen)]
        seen.append(status)
        return httpx.Response(status, json={"ok": status == 200})

    return httpx.MockTransport(handle), seen


def test_call_service_retries_server_errors() -> None:
    transport, seen = _transport([503, 500, 200])
    assert call_service("GET", "http://x/y", transport=transport, backoff=0) == {"ok": True}
    assert seen == [503, 500, 200]


def test_call_service_gives_up() -> None:
    transport, seen = _transport([503, 503])
    with pytest.raises(ServiceError, match="after 2 attempts"):
        call_service("GET", "http://x/y", attempts=2, transport=transport, backoff=0)


def test_call_service_does_not_retry_client_errors() -> None:
    transport, seen = _transport([404, 200])
    with pytest.raises(ServiceError, match="404"):
        call_service("GET", "http://x/y", transport=transport, backoff=0)
    assert seen == [404]


# -- The world service ---------------------------------------------------------------


def test_world_service(world: World) -> None:
    client = TestClient(world_api.create_app(world))
    assert client.get("/healthz").json()["ok"] is True
    bug = client.post("/plant", json={"kind": "memory-leak"}).json()
    assert bug["kind"] == "memory-leak"

    world.state.bug_rate = 0.0  # Only harmless commits from now on.
    for _ in range(20):
        body = client.post("/tick", json={"n": 1}).json()
        if body["new_cases"]:
            break
    assert body["new_cases"] == ["world-001"]
    assert body["status"]["bugs_caught"] == 1

    case = client.get("/cases/world-001").json()
    assert case["culprit_sha"] == bug["culprit_sha"]
    assert len(client.get("/cases").json()) == 1
    assert client.get("/cases/nope").status_code == 404
    assert client.get("/commits", params={"limit": 2}).json()[0]["sha"] == world.state.head
    assert client.post("/tick", json={"n": 0}).status_code == 422


# -- The hunter ----------------------------------------------------------------------


class Cases:
    def __init__(self, cases: list[Case]) -> None:
        self.cases = {case.id: case for case in cases}

    def get(self, case_id: str) -> Case:
        if case_id not in self.cases:
            raise ServiceError(f"no case {case_id}")
        return self.cases[case_id]

    def all_ids(self) -> list[str]:
        return list(self.cases)


class Scripted:
    """A method that crashes a set number of times, then answers with fixed suspects."""

    name = "scripted"

    def __init__(self, suspects: list[str], crashes: int = 0, cost: float = 0.10) -> None:
        self.suspects = suspects
        self.crashes = crashes
        self.cost = cost
        self.calls = 0

    def predict(self, case: Case, tools: GitTools) -> Prediction:
        self.calls += 1
        if self.calls <= self.crashes:
            raise ConnectionError("network down")
        return Prediction(
            case_id=case.id, method=self.name, suspects=self.suspects, cost_usd=self.cost
        )


@pytest.fixture
def case(agent_case: tuple[Case, GitTools, FakeKernel]) -> Case:
    return agent_case[0]


def _hunter(
    case: Case, kernel: Path, method: Scripted, budget: float = 1.0, db: Path | None = None
) -> Hunter:
    return Hunter(
        store=HuntStore(db or Path(":memory:")),
        cases=Cases([case]),
        methods={"scripted": lambda: method},
        repo=kernel,
        daily_budget_usd=budget,
        workers=0,  # Tests run jobs by hand with run_one().
    )


def test_hunt_runs_and_is_graded(case: Case, fake_kernel: FakeKernel) -> None:
    hunter = _hunter(case, fake_kernel.path, Scripted([case.culprit_sha[:12]]))
    hunt = hunter.submit(case.id, "scripted")
    assert hunt.status is HuntStatus.QUEUED
    done = hunter.run_one()
    assert done is not None and done.status is HuntStatus.DONE
    assert done.rank == 1 and done.attempts == 1 and done.cost_usd == pytest.approx(0.10)
    assert hunter.run_one() is None  # The queue is empty.


def test_crash_is_retried_then_fails(case: Case, fake_kernel: FakeKernel) -> None:
    method = Scripted(["abc1234"], crashes=1)
    hunter = _hunter(case, fake_kernel.path, method)
    hunter.submit(case.id, "scripted")
    first = hunter.run_one()
    assert first is not None and first.status is HuntStatus.QUEUED
    assert "network down" in (first.error or "")
    second = hunter.run_one()
    assert second is not None and second.status is HuntStatus.DONE and second.attempts == 2

    always = _hunter(case, fake_kernel.path, Scripted([], crashes=99))
    always.submit(case.id, "scripted")
    always.run_one()
    last = always.run_one()
    assert last is not None and last.status is HuntStatus.FAILED


def test_daily_budget(case: Case, fake_kernel: FakeKernel) -> None:
    hunter = _hunter(case, fake_kernel.path, Scripted([], cost=0.30), budget=0.50)
    hunter.submit(case.id, "scripted")
    hunter.submit(case.id, "scripted")
    hunter.submit(case.id, "scripted")
    hunter.run_one()
    hunter.run_one()  # Starts with $0.20 left, finishes at $0.60.
    skipped = hunter.run_one()
    assert skipped is not None and skipped.status is HuntStatus.SKIPPED
    assert hunter.spent_today() == pytest.approx(0.60)

    client = TestClient(hunter_api.create_app(hunter))
    response = client.post("/hunts", json={"case_id": case.id, "method": "scripted"})
    assert response.status_code == 429 and "budget" in response.json()["detail"]
    assert client.get("/budget").json()["left_usd"] == 0


def test_running_hunts_resume_after_restart(
    case: Case, fake_kernel: FakeKernel, tmp_path: Path
) -> None:
    db = tmp_path / "hunts.db"
    first = _hunter(case, fake_kernel.path, Scripted([]), db=db)
    hunt = first.submit(case.id, "scripted")
    first.store.claim_next()  # The service stops while this hunt runs.

    again = _hunter(case, fake_kernel.path, Scripted([]), db=db)
    again.start()
    assert again.store.get(hunt.id).status is HuntStatus.QUEUED
    done = again.run_one()
    assert done is not None and done.status is HuntStatus.DONE and done.attempts == 2
    again.stop()


def test_hunter_service(case: Case, fake_kernel: FakeKernel) -> None:
    hunter = _hunter(case, fake_kernel.path, Scripted([case.culprit_sha[:12]]))
    with TestClient(hunter_api.create_app(hunter, Cases([case]))) as client:  # type: ignore[arg-type]
        assert client.get("/methods").json() == ["scripted"]
        assert (
            client.post("/hunts", json={"case_id": "nope", "method": "scripted"}).status_code == 404
        )
        assert client.post("/hunts", json={"case_id": case.id, "method": "x"}).status_code == 400

        queued = client.post("/hunts/sweep", json={"method": "scripted"}).json()
        assert [hunt["case_id"] for hunt in queued] == [case.id]
        assert client.post("/hunts/sweep", json={"method": "scripted"}).json() == []

        hunter.run_one()
        hunt = client.get(f"/hunts/{queued[0]['id']}").json()
        assert hunt["status"] == "done" and hunt["rank"] == 1
        assert client.get(f"/hunts/{hunt['id']}/trace").status_code == 404  # No trace kept.
        assert client.get("/hunts/999").status_code == 404
        assert client.get("/healthz").json()["hunts"] == {"done": 1}


# -- The agent's past-bugs search ----------------------------------------------------


def test_agent_search_tool(agent_case: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, kernel = agent_case
    asked: list[tuple[str, str]] = []

    def knowledge(query: str, for_case: Case) -> str:
        asked.append((query, for_case.id))
        return "Past bug fixed 2024-01-01: Fix RX ring"

    fake = FakeClaude(
        [
            _response(_tool("search_past_bugs", {"query": "rx ring"}, "a")),
            _response(_submit([kernel.shas["add_rx"][:12]])),
        ]
    )
    agent = _agent(fake, knowledge=knowledge)
    prediction = agent.predict(case, tools)

    assert prediction.error is None and asked == [("rx ring", case.id)]
    request = fake.requests[0]
    assert "search_past_bugs" in request["system"]
    names = [tool["name"] for tool in request["tools"]]
    assert names[-2:] == ["search_past_bugs", "submit_answer"]
    result = fake.requests[1]["messages"][-1]["content"][0]
    assert result["content"].startswith("Past bug") and result["is_error"] is False


def test_agent_goes_on_when_search_is_down(agent_case: tuple[Case, GitTools, FakeKernel]) -> None:
    case, tools, _ = agent_case

    def broken(query: str, for_case: Case) -> str:
        raise ServiceError("knowledge service down")

    fake = FakeClaude(
        [_response(_tool("search_past_bugs", {"query": "rx"}, "a")), _response(_submit([]))]
    )
    _agent(fake, knowledge=broken).predict(case, tools)
    result = fake.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "not available" in result["content"]


def test_agent_without_search_has_no_search_tool(
    agent_case: tuple[Case, GitTools, FakeKernel],
) -> None:
    case, tools, _ = agent_case
    fake = FakeClaude([_response(_submit([]))])
    _agent(fake).predict(case, tools)
    assert "search_past_bugs" not in [tool["name"] for tool in fake.requests[0]["tools"]]


def test_knowledge_client_sends_the_time_fence(
    agent_case: tuple[Case, GitTools, FakeKernel], monkeypatch: pytest.MonkeyPatch
) -> None:
    from reg_hunt.services import knowledge_client

    case = agent_case[0]
    sent: dict[str, Any] = {}

    def fake_call(method: str, url: str, **kwargs: Any) -> Any:
        sent.update(kwargs["json_body"], url=url)
        return {"text": "hits"}

    monkeypatch.setattr(knowledge_client, "call_service", fake_call)
    assert knowledge_client.KnowledgeClient("http://k/")("rx", case) == "hits"
    assert sent["url"] == "http://k/search"
    assert sent["before"] == case.fix_date.isoformat() and sent["exclude"] == [case.id]
