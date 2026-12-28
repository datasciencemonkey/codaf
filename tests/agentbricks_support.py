"""Test doubles for the embedded Agent Bricks main agent (#182): a fake Unity Gateway model.

``FakeGateway`` is an ``httpx2.MockTransport`` handler speaking the OpenAI-compatible
chat-completions streaming protocol the production ``OpenAIChatCompletionsModel`` uses, so tests
drive the real Agents SDK model client with no live model call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import httpx2

from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.developer.agent.part import DeveloperAgent
from codaf.github.public_repo import lookup_public_repo
from codaf.part import AgentPart
from codaf.validation.part import ValidationAgent

MODEL = "system.ai.claude-opus-5-5"
_SHARED = ("conn", "a2ui_engine", "workspace_host", "broker", "genie")


def main_agent(
    *,
    ticket_drafter: Any,
    developer_mode: bool = True,
    repo_lookup: Any = lookup_public_repo,
    router: Any = None,
    **core: Any,
) -> AgentBricksMainAgent:
    """The agent with the parts of one app (``codaf.editions``), on a test's own seams."""
    parts: list[AgentPart] = [
        ValidationAgent(
            conn=core.get("conn"),
            settings=SimpleNamespace(developer_mode=developer_mode, app_host="localhost"),
        )
    ]
    if developer_mode:
        parts.append(
            DeveloperAgent(
                ticket_drafter=ticket_drafter,
                repo_lookup=repo_lookup,
                router=router,
                **{k: core.get(k) for k in _SHARED},
            )
        )
    return AgentBricksMainAgent(parts=parts, **core)


def tool_call(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"tool": name, "args": args or {}}


def text(content: str, *, finish: str = "stop") -> dict[str, Any]:
    """A text reply; ``finish="length"`` is one cut off at max_tokens (#257)."""
    return {"text": content, "finish": finish}


def refusal(content: str = "I can't help with that.") -> dict[str, Any]:
    """The model declines: chat completions' ``delta.refusal`` (#257)."""
    return {"refusal": content}


def thought_then_text(content: str) -> dict[str, Any]:
    """A reply that thinks first: the live Unity Gateway streams the reasoning as a typed-parts
    ``delta.content`` list (#206, AGENTS.md section 6), then the text as strings."""
    return {"text": content, "thinking": True}


def _chunk(delta: dict[str, Any], finish: str | None = None) -> dict[str, Any]:
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": MODEL,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _sse(step: dict[str, Any], call_no: int) -> bytes:
    chunks: list[dict[str, Any]] = []
    if "tool" in step:
        chunks.append(
            _chunk(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": f"call_{call_no}",
                            "type": "function",
                            "function": {
                                "name": step["tool"],
                                "arguments": json.dumps(step["args"]),
                            },
                        }
                    ],
                }
            )
        )
        chunks.append(_chunk({}, "tool_calls"))
    elif "refusal" in step:
        chunks.append(_chunk({"role": "assistant", "refusal": step["refusal"]}))
        chunks.append(_chunk({}, "stop"))
    else:
        words = step["text"].split(" ")
        chunks.append(_chunk({"role": "assistant", "content": ""}))
        if step.get("thinking"):
            summary = [{"type": "summary_text", "text": "", "signature": "SIG-thinking"}]
            chunks.append(
                _chunk(
                    {
                        "content": [{"type": "reasoning", "summary": summary}],
                        "reasoning_content": "SIG-thinking as reasoning_content",
                    }
                )
            )
        for i, word in enumerate(words):
            chunks.append(_chunk({"content": word if i == 0 else f" {word}"}))
        chunks.append(_chunk({}, step.get("finish", "stop")))
    chunks.append(
        {
            "id": "chatcmpl-fake",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": MODEL,
            "choices": [],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        }
    )
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return body.encode()


@dataclass
class FakeGateway:
    """Scripted model steps; records every request (url, headers, JSON body).

    Streaming calls are the agent's turns (``requests``); a non-streaming call is the #206
    conversation-summary refresh (``summary_requests``), answered with ``summary``.
    """

    steps: list[dict[str, Any]]
    requests: list[dict[str, Any]] = field(default_factory=list)
    status: int = 200
    fail_from: int = 1  # with status != 200, the first failing call (1-based)
    summary: str | list[dict[str, Any]] = "The owner and the agent talked."
    summary_requests: list[dict[str, Any]] = field(default_factory=list)
    summary_status: int = 200
    summary_finish: str = "stop"

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content.decode("utf-8"))
        record = {"url": str(request.url), "headers": dict(request.headers), "body": body}
        if not body.get("stream"):
            self.summary_requests.append(record)
            if self.summary_status != 200:
                return httpx2.Response(self.summary_status, json={"error": {"message": "down"}})
            return httpx2.Response(
                200,
                json={
                    "id": "chatcmpl-summary",
                    "object": "chat.completion",
                    "created": 0,
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": self.summary},
                            "finish_reason": self.summary_finish,
                        }
                    ],
                    "usage": {"prompt_tokens": 300, "completion_tokens": 40, "total_tokens": 340},
                },
            )
        self.requests.append(record)
        if self.status != 200 and len(self.requests) >= self.fail_from:
            return httpx2.Response(
                self.status,
                json={"error": {"message": "slow down", "type": "rate_limit"}},
                headers={"retry-after": "0"},
            )
        step = self.steps[min(len(self.requests), len(self.steps)) - 1]
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse(step, len(self.requests)),
        )

    @property
    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self)

    def tool_names(self, index: int = 0) -> set[str]:
        return {t["function"]["name"] for t in self.requests[index]["body"].get("tools", [])}

    def messages_dump(self, index: int) -> str:
        return json.dumps(self.requests[index]["body"]["messages"])
