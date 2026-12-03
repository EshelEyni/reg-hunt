"""Tests for the past-bugs search (BM25) and the knowledge service."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from reg_hunt.knowledge import BugIndex, PastBug, format_hits, past_bugs, tokenize
from reg_hunt.services.knowledge_api import create_app
from tests.test_evaluation import _case


def _bug(bug_id: str, title: str, report: str, day: int) -> PastBug:
    return PastBug(
        id=bug_id,
        date=datetime(2025, 1, day, tzinfo=UTC),
        title=title,
        report=report,
        culprit_sha=bug_id * 8,
        culprit_subject=f"culprit of {bug_id}",
    )


BUGS = [
    _bug("aaaaa", "Fix RX ring overflow", "mlx5e_rx_poll reads past the ring end.", 1),
    _bug("bbbbb", "Fix eswitch leak", "esw_acl_setup leaks the flow group on error.", 2),
    _bug("ccccc", "Fix RX page leak", "mlx5e_rx_alloc_page leaks a page when DMA fails.", 3),
    _bug("ddddd", "Fix health crash", "health poll crashes on a firmware reset.", 4),
]


def test_tokenize_splits_code_names() -> None:
    tokens = tokenize("The mlx5e_rx_poll() fails.")
    assert "mlx5e_rx_poll" in tokens and "poll" in tokens and "fails" in tokens
    assert "the" not in tokens and "mlx5e" not in tokens  # Stop words.


def test_search_ranks_by_shared_rare_words() -> None:
    index = BugIndex(BUGS)
    hits = index.search("eswitch flow group leak")
    assert hits[0].bug.id == "bbbbb"
    assert [hit.bug.id for hit in index.search("rx ring overflow in mlx5e_rx_poll")][:1] == [
        "aaaaa"
    ]
    assert index.search("nothing matches zzzz") == []


def test_search_respects_the_time_fence_and_exclusions() -> None:
    index = BugIndex(BUGS)
    before = datetime(2025, 1, 3, tzinfo=UTC)  # Only bugs fixed on days 1 and 2.
    ids = {hit.bug.id for hit in index.search("rx leak page", k=10, before=before)}
    assert ids <= {"aaaaa", "bbbbb"} and "ccccc" not in ids
    ids = {hit.bug.id for hit in index.search("rx leak page", k=10, exclude=["ccccc"])}
    assert "ccccc" not in ids


def test_format_hits() -> None:
    hits = BugIndex(BUGS).search("health firmware reset")
    text = format_hits(hits, report_chars=10)
    assert "Fix health crash" in text and "Caused by ddddddddddd" in text
    assert "health pol..." in text
    assert format_hits([]) == "No similar past bugs found."


def test_world_cases_are_not_past_bugs() -> None:
    cases = [_case("a1"), _case("w1", split="world")]
    assert [bug.id for bug in past_bugs(cases)] == ["a1"]


def test_knowledge_service() -> None:
    client = TestClient(create_app(BugIndex(BUGS)))
    assert client.get("/healthz").json() == {"ok": True, "bugs": 4}
    response = client.post("/search", json={"query": "eswitch leak", "k": 1})
    assert response.status_code == 200
    body = response.json()
    assert [hit["bug"]["id"] for hit in body["hits"]] == ["bbbbb"]
    assert "Fix eswitch leak" in body["text"]
    assert response.headers["X-Request-ID"]
    assert client.post("/search", json={"query": ""}).status_code == 422
