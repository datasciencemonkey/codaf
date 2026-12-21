"""Unity Gateway chat completions without typed reasoning parts (#206, AGENTS.md section 6).

When a ``system.ai`` Claude model thinks, ``/ai-gateway/mlflow/v1`` returns ``content`` as a list
of typed parts (``{"type": "reasoning", "summary": [...], ...signature}``, then
``{"type": "text", ...}``) instead of a string, both streaming (``delta.content``) and not
(``message.content``). openai-agents 0.27 only understands string content, so a turn in which
the model thought failed with a ``ValidationError``. ``GatewayChatCompletionsModel`` keeps only
the ``text`` parts: reasoning is never shown, stored in the session, or replayed.

It overrides ``OpenAIChatCompletionsModel._fetch_response`` (the one place the SDK gets the
provider's stream). The SDK is pinned ``<0.28``; the main-agent test with a thinking reply breaks
loudly if that seam moves.
"""

from __future__ import annotations

from typing import Any

from agents import OpenAIChatCompletionsModel


def reply_text(content: Any) -> str:
    """A chat-completions ``content``: a string as is, typed parts as their ``text`` parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


class _TextOnlyChunks:
    """The provider's chunk stream with every typed-parts ``delta.content`` reduced to text."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    @property
    def response(self) -> Any:  # the SDK reads the request id from its headers
        return getattr(self._inner, "response", None)

    def __aiter__(self) -> _TextOnlyChunks:
        return self

    async def __anext__(self) -> Any:
        chunk = await self._inner.__anext__()
        for choice in getattr(chunk, "choices", None) or []:
            delta = getattr(choice, "delta", None)
            if delta is not None and isinstance(delta.content, list):
                delta.content = reply_text(delta.content) or None
        return chunk

    async def aclose(self) -> None:
        close = getattr(self._inner, "close", None)
        if callable(close):
            await close()


class GatewayChatCompletionsModel(OpenAIChatCompletionsModel):
    """``OpenAIChatCompletionsModel`` that drops typed reasoning parts (see module docstring)."""

    async def _fetch_response(self, *args: Any, **kwargs: Any) -> Any:
        result = await super()._fetch_response(*args, **kwargs)  # type: ignore[call-overload]
        if isinstance(result, tuple):
            response, stream = result
            return response, _TextOnlyChunks(stream)
        for choice in getattr(result, "choices", None) or []:
            if isinstance(choice.message.content, list):
                choice.message.content = reply_text(choice.message.content) or None
        return result
