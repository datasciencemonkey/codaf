"""TDD tests for Unity Gateway LLMClient and MockLLMClient accounting."""

from __future__ import annotations

import json

import httpx
import pytest

from codaf.llm.client import (
    LLMClient,
    LLMClientError,
    LLMMessage,
    MockLLMClient,
    UnityGatewayLLMClient,
)
from codaf.protocols import FakeCredentialBroker


async def test_unity_gateway_llm_client_uses_obo_or_broker_and_tracks_usage() -> None:
    captured: list[tuple[str, str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((str(request.url), request.headers.get("authorization", ""), body))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "Hello from UG"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    broker = FakeCredentialBroker(token="broker-tok")
    client = UnityGatewayLLMClient(
        workspace_host="https://ws.cloud.databricks.com",
        default_model="system.ai.claude-sonnet-4-5",
        broker=broker,
        transport=httpx.MockTransport(handler),
    )
    assert isinstance(client, LLMClient)

    # 1. Interactive call with OBO token uses OBO token
    r1 = await client.complete(
        [LLMMessage(role="user", content="hi")],
        obo_token="obo-tok-123",
    )
    assert r1.content == "Hello from UG"
    assert r1.prompt_tokens == 100
    assert r1.completion_tokens == 50
    assert r1.estimated_usd > 0
    assert captured[0][0] == "https://ws.cloud.databricks.com/ai-gateway/mlflow/v1/chat/completions"
    assert captured[0][1] == "Bearer obo-tok-123"

    # 2. Background call without OBO falls back to CredentialBroker token
    r2 = await client.complete([LLMMessage(role="user", content="background")])
    assert r2.content == "Hello from UG"
    assert captured[1][1] == "Bearer broker-tok"


async def test_unity_gateway_llm_client_raises_on_http_error() -> None:
    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="gateway unavailable")

    client = UnityGatewayLLMClient(
        workspace_host="https://ws.cloud.databricks.com",
        default_model="system.ai.claude-sonnet-4-5",
        broker=FakeCredentialBroker(),
        transport=httpx.MockTransport(fail_handler),
    )
    with pytest.raises(LLMClientError, match="503"):
        await client.complete([LLMMessage(role="user", content="hi")])


async def test_mock_llm_client_records_calls() -> None:
    mock = MockLLMClient(responses=["first", "second"])
    assert isinstance(mock, LLMClient)
    r1 = await mock.complete([LLMMessage(role="user", content="q1")])
    r2 = await mock.complete([LLMMessage(role="user", content="q2")])
    assert r1.content == "first"
    assert r2.content == "second"
    assert len(mock.calls) == 2
