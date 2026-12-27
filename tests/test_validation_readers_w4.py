"""The demo, diagram and document readers (#372), over a fake HTTP transport."""

from __future__ import annotations

import json
import logging
import traceback
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from codaf.validation import gateway

HOST = "https://workspace.example.com"
TOKEN = "owner-token-value"


class Answer(BaseModel):
    ok: bool


def reply(content: Any, *, tokens: int = 9000) -> httpx.Response:
    if not isinstance(content, str | list):
        content = json.dumps(content)
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": tokens},
        },
    )


class FakeGateway:
    """Answers each request with the next scripted step (a response, or an error to raise)."""

    def __init__(self, *steps: httpx.Response | Exception) -> None:
        self.steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    @property
    def access(self) -> dict[str, Any]:
        return {"host": HOST, "token": TOKEN, "transport": httpx.MockTransport(self)}

    def body(self, index: int = 0) -> dict[str, Any]:
        return json.loads(self.requests[index].content)

    def prompt(self, index: int = 0) -> str:
        """Every text part the model was sent."""
        texts = []
        for message in self.body(index)["messages"]:
            content = message["content"]
            parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
            texts += [part["text"] for part in parts if part["type"] == "text"]
        return "\n".join(texts)


async def ask(fake: FakeGateway, text: str = "question") -> gateway.Reply[Answer]:
    return await gateway.ask([gateway.text_part(text)], Answer, **fake.access)


# --- gateway ---------------------------------------------------------------------------------


async def test_typed_text_parts_are_joined_and_a_json_fence_is_stripped() -> None:
    fake = FakeGateway(
        reply(
            [
                {"type": "reasoning", "summary": [{"text": "thinking"}]},
                {"type": "text", "text": '```json\n{"ok":'},
                {"type": "text", "text": " true}\n```"},
            ],
            tokens=1234,
        )
    )
    result = await ask(fake)
    assert result.value == Answer(ok=True)
    assert result.input_tokens == 1234
    request = fake.requests[0]
    assert request.url == f"{HOST}/ai-gateway/mlflow/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"


async def test_an_invalid_reply_is_asked_again_once() -> None:
    fake = FakeGateway(reply("not json"), reply({"ok": True}))
    assert (await ask(fake)).value.ok is True
    assert len(fake.requests) == 2


@pytest.mark.parametrize(
    "bad",
    [reply({"ok": "maybe"}), httpx.Response(200, text="<html>"), httpx.Response(200, json=[1])],
    ids=["wrong shape", "body is not json", "body is not an object"],
)
async def test_two_invalid_replies_are_unusable(bad: httpx.Response) -> None:
    fake = FakeGateway(bad, bad)
    with pytest.raises(gateway.UnusableAnswer) as caught:
        await ask(fake)
    assert caught.value.code == "invalid_reply"
    assert len(fake.requests) == 2


@pytest.mark.parametrize(
    ("step", "error", "code"),
    [
        (httpx.Response(401), gateway.AuthExpired, "http_401"),
        (httpx.Response(429), gateway.TemporaryFailure, "http_429"),
        (httpx.Response(503), gateway.TemporaryFailure, "http_503"),
        (httpx.ReadTimeout("slow"), gateway.TemporaryFailure, "timeout"),
        (httpx.RemoteProtocolError("cut"), gateway.TemporaryFailure, "connection"),
        (httpx.Response(400), gateway.PermanentFailure, "http_400"),
        (httpx.Response(302), gateway.PermanentFailure, "http_302"),
    ],
)
async def test_each_failure_has_its_own_type_and_is_not_retried_here(
    step: httpx.Response | Exception, error: type[gateway.GatewayError], code: str
) -> None:
    fake = FakeGateway(step)
    with pytest.raises(error) as caught:
        await ask(fake)
    assert caught.value.code == code
    assert len(fake.requests) == 1


async def test_a_body_over_the_limit_is_refused_before_it_is_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gateway, "MAX_REQUEST_BYTES", 1000)
    fake = FakeGateway()
    with pytest.raises(gateway.PermanentFailure) as caught:
        await ask(fake, "x" * 1000)
    assert caught.value.code == "request_too_large"
    assert fake.requests == []


async def test_content_and_tokens_stay_out_of_logs_and_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    secret_reply = reply('{"ok": "reply-secret"}')
    prompt, shown = "prompt-secret", ""
    for steps in (
        (secret_reply, secret_reply),
        (httpx.Response(400, text="echo prompt-secret"),),
        (httpx.LocalProtocolError(f"Illegal header value b'Bearer {TOKEN}'"),),
    ):
        with pytest.raises(gateway.GatewayError) as caught:
            await ask(FakeGateway(*steps), prompt)
        # A logged traceback also prints any error this one was raised from.
        shown += "".join(traceback.format_exception(caught.value))
    logged = shown + "\n".join(record.getMessage() for record in caplog.records)
    assert "status=400" in logged
    for private in ("prompt-secret", "reply-secret", TOKEN):
        assert private not in logged
