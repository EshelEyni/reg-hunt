"""Tests for the client that calls the knowledge service."""

from typing import Any

import pytest

from conftest import FakeKernel
from libs.agents.tools import GitTools
from libs.common import knowledge_client
from libs.data.dataset import Case


def test_knowledge_client_sends_the_time_fence(
    agent_case: tuple[Case, GitTools, FakeKernel], monkeypatch: pytest.MonkeyPatch
) -> None:
    case = agent_case[0]
    sent: dict[str, Any] = {}

    def fake_call(method: str, url: str, **kwargs: Any) -> Any:
        sent.update(kwargs["json_body"], url=url)
        return {"text": "hits"}

    monkeypatch.setattr(knowledge_client, "call_service", fake_call)
    assert knowledge_client.KnowledgeClient("http://k/")("rx", case) == "hits"
    assert sent["url"] == "http://k/search"
    assert sent["before"] == case.fix_date.isoformat() and sent["exclude"] == [case.id]
