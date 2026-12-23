"""Tests for the hunter service, and for calls between services."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.hunter import api as hunter_api
from apps.hunter.queue import CaseNotFound, DatasetCases, Hunter, HuntStatus, HuntStore
from conftest import FakeKernel
from libs.agents.prediction import Prediction
from libs.agents.tests.test_agent import FakeClaude, _agent, _response, _submit, _tool
from libs.agents.tools import GitTools
from libs.common.common import ServiceError, call_service
from libs.data.dataset import Case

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


# -- The hunter ----------------------------------------------------------------------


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
        cases=DatasetCases([case]),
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


class FreeScripted(Scripted):
    """Like a local model: it costs nothing."""

    free = True


def test_free_method_runs_after_the_budget_is_used(case: Case, fake_kernel: FakeKernel) -> None:
    paid = Scripted([], cost=0.60)
    free = FreeScripted([], cost=0.0)
    hunter = Hunter(
        store=HuntStore(Path(":memory:")),
        cases=DatasetCases([case]),
        methods={"scripted": lambda: paid, "local": lambda: free},
        repo=fake_kernel.path,
        daily_budget_usd=0.50,
        workers=0,
    )
    hunter.submit(case.id, "scripted")
    hunter.run_one()  # The budget is now used up.
    hunter.submit(case.id, "local")
    done = hunter.run_one()
    assert done is not None and done.status is HuntStatus.DONE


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
    with TestClient(hunter_api.create_app(hunter, DatasetCases([case]))) as client:
        assert client.get("/methods").json() == ["scripted"]
        assert (
            client.post("/hunts", json={"case_id": "nope", "method": "scripted"}).status_code == 404
        )
        assert client.post("/hunts", json={"case_id": case.id, "method": "x"}).status_code == 400

        queued = client.post("/hunts", json={"case_id": case.id, "method": "scripted"}).json()
        hunter.run_one()
        hunt = client.get(f"/hunts/{queued['id']}").json()
        assert hunt["status"] == "done" and hunt["rank"] == 1
        assert client.get(f"/hunts/{hunt['id']}/trace").status_code == 404  # No trace kept.
        assert client.get("/hunts/999").status_code == 404
        assert client.get("/healthz").json()["hunts"] == {"done": 1}


def test_case_list(agent_case: tuple[Case, GitTools, FakeKernel]) -> None:
    case = agent_case[0]
    older = case.model_copy(
        update={"id": "older", "split": "test", "fix_date": case.fix_date.replace(year=2001)}
    )
    cases = DatasetCases([older, case])
    page = cases.find()
    assert page.total == 2 and [item.id for item in page.cases] == [case.id, "older"]
    assert page.cases[0].title == case.bug_report.split("\n")[0]
    assert [item.id for item in cases.find(split="test").cases] == ["older"]
    assert cases.find(query="no-such-word").total == 0
    assert cases.find(limit=1, offset=1).cases[0].id == "older"
    with pytest.raises(CaseNotFound):
        cases.get("nope")

    hunter = _hunter(case, agent_case[2].path, Scripted([]))
    client = TestClient(hunter_api.create_app(hunter, cases))
    assert client.get("/cases", params={"split": "dev"}).json()["total"] == 1
    assert client.get(f"/cases/{case.id}").json()["culprit_sha"] == case.culprit_sha
    assert client.get("/cases/nope").status_code == 404
    assert client.get("/cases", params={"split": "world"}).status_code == 422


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
    from apps.knowledge import client as knowledge_client

    case = agent_case[0]
    sent: dict[str, Any] = {}

    def fake_call(method: str, url: str, **kwargs: Any) -> Any:
        sent.update(kwargs["json_body"], url=url)
        return {"text": "hits"}

    monkeypatch.setattr(knowledge_client, "call_service", fake_call)
    assert knowledge_client.KnowledgeClient("http://k/")("rx", case) == "hits"
    assert sent["url"] == "http://k/search"
    assert sent["before"] == case.fix_date.isoformat() and sent["exclude"] == [case.id]
