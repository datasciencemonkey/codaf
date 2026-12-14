"""Unity Gateway OpenAI-compatible LLMClient with token/cost accounting and MockLLMClient."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import httpx

from codaf.llm.pricing import build_gateway_request_tags, compute_usd_cost
from codaf.protocols import CredentialBroker

# Conservative default pricing estimate (USD per 1M tokens) for soft accounting
DEFAULT_INPUT_USD_PER_M = 3.0
DEFAULT_OUTPUT_USD_PER_M = 15.0


class LLMClientError(RuntimeError):
    """Raised when an upstream Unity Gateway model call fails."""


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class LLMResponse:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    estimated_usd: float


@runtime_checkable
class LLMClient(Protocol):
    """Unified async LLM completion interface for drafting, A2UI synthesis, and Genie summaries."""

    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        model: str | None = None,
        obo_token: str | None = None,
        temperature: float = 0.0,
    ) -> LLMResponse: ...


def _estimate_usd(prompt_tokens: int, completion_tokens: int) -> float:
    return round(
        (prompt_tokens / 1_000_000.0) * DEFAULT_INPUT_USD_PER_M
        + (completion_tokens / 1_000_000.0) * DEFAULT_OUTPUT_USD_PER_M,
        6,
    )


class UnityGatewayLLMClient:
    """Calls Databricks Unity Gateway /ai-gateway/mlflow/v1/chat/completions via httpx."""

    def __init__(
        self,
        *,
        workspace_host: str,
        default_model: str,
        broker: CredentialBroker | None = None,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        timeout_seconds: float = 60.0,
    ) -> None:
        self._base = workspace_host.rstrip("/")
        self._default_model = default_model
        self._broker = broker
        self._transport = transport
        self._timeout = timeout_seconds

    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        model: str | None = None,
        obo_token: str | None = None,
        temperature: float = 0.0,
        factory_id: str | None = None,
        mode: str = "completion",
        run_id: str | None = None,
    ) -> LLMResponse:
        token = (obo_token or "").strip()
        if not token:
            if self._broker is None:
                raise LLMClientError("No OBO token or CredentialBroker available for LLM call")
            token = await self._broker.get_access_token()

        target_model = model or self._default_model
        url = f"{self._base}/ai-gateway/mlflow/v1/chat/completions"
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Databricks-Ai-Gateway-Request-Tags": build_gateway_request_tags(
                factory_id=factory_id, mode=mode, run_id=run_id
            ),
        }

        async with httpx.AsyncClient(
            transport=self._transport,
            timeout=self._timeout,
        ) as client:
            resp = await client.post(url, json=payload, headers=headers)

        if resp.status_code >= 400:
            raise LLMClientError(f"Unity Gateway LLM call failed ({resp.status_code}): {resp.text}")

        data = resp.json()
        choices = data.get("choices") or []
        content = ""
        if choices:
            content = str((choices[0].get("message") or {}).get("content") or "")
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        return LLMResponse(
            content=content,
            model=target_model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            estimated_usd=compute_usd_cost(
                model=target_model,
                input_tokens=prompt_tokens,
                output_tokens=completion_tokens,
            ),
        )


class MockLLMClient:
    """Deterministic in-memory LLMClient for unit and integration tests."""

    def __init__(self, responses: list[str] | None = None, model: str = "mock-model") -> None:
        self._responses = list(responses or ["ok"])
        self._idx = 0
        self._model = model
        self.calls: list[list[LLMMessage]] = []

    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        model: str | None = None,
        obo_token: str | None = None,
        temperature: float = 0.0,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        text = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        prompt_toks = sum(max(1, len(m.content) // 4) for m in messages)
        comp_toks = max(1, len(text) // 4)
        return LLMResponse(
            content=text,
            model=model or self._model,
            prompt_tokens=prompt_toks,
            completion_tokens=comp_toks,
            estimated_usd=_estimate_usd(prompt_toks, comp_toks),
        )
