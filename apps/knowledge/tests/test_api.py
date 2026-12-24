"""Tests for the knowledge service's web API."""

from fastapi.testclient import TestClient

from apps.knowledge.api import create_app
from libs.knowledge.search import BugIndex
from libs.knowledge.tests.test_search import BUGS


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
