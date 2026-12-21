"""Unity Gateway chat completions without typed reasoning parts (#206, AGENTS.md section 6).

When a ``system.ai`` Claude model thinks, ``/ai-gateway/mlflow/v1`` returns ``content`` as a list
of typed parts (``{"type": "reasoning", "summary": [...], ...signature}``, then
``{"type": "text", ...}``) instead of a string, both streaming (``delta.content``) and not
(``message.content``). openai-agents 0.27 only understands string content, so a turn in which
the model thought failed with a ``ValidationError``. ``GatewayChatCompletionsModel`` keeps only
the ``text`` parts (and drops other reasoning fields): reasoning is never shown, stored in the
session, or replayed. Live on 9cefok, a turn that thought, called tools and was asked again
without its reasoning parts was accepted (HTTP 200).

It overrides ``OpenAIChatCompletionsModel._fetch_response`` (the one place the SDK gets the
provider's stream). It also keeps the last ``finish_reason`` it saw (``finish_reason``): the SDK
drops it, and a reply cut off at ``max_tokens`` (``"length"``) ends ``truncated`` (#257). The
SDK is pinned ``<0.28``; the main-agent test with a thinking reply breaks loudly if that seam
moves.
"""

from __future__ import annotations

import inspect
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


# Other reasoning fields an OpenAI-compatible provider may send; the SDK would turn them into a
# reasoning item stored in the session, so they are dropped too (defense in depth).
_REASONING_FIELDS = ("reasoning_content", "reasoning", "thinking_blocks")


def _text_only(message: Any) -> None:
    if isinstance(message.content, list):
        message.content = reply_text(message.content) or None
    for name in _REASONING_FIELDS:
        if getattr(message, name, None) is not None:
            setattr(message, name, None)


class _TextOnlyChunks:
    """The provider's chunk stream with every typed-parts ``delta.content`` reduced to text."""

    def __init__(self, inner: Any, model: GatewayChatCompletionsModel) -> None:
        self._inner = inner
        self._model = model

    @property
    def response(self) -> Any:  # the SDK reads the request id from its headers
        return getattr(self._inner, "response", None)

    def __aiter__(self) -> _TextOnlyChunks:
        return self

    async def __anext__(self) -> Any:
        chunk = await self._inner.__anext__()
        for choice in getattr(chunk, "choices", None) or []:
            if getattr(choice, "delta", None) is not None:
                _text_only(choice.delta)
            if getattr(choice, "finish_reason", None):
                self._model.finish_reason = str(choice.finish_reason)
        return chunk

    async def aclose(self) -> None:
        for name in ("aclose", "close"):  # as the SDK's own close helper
            close = getattr(self._inner, name, None)
            if callable(close):
                result = close()
                if inspect.isawaitable(result):
                    await result
                return


class GatewayChatCompletionsModel(OpenAIChatCompletionsModel):
    """``OpenAIChatCompletionsModel`` that drops typed reasoning parts (see module docstring)."""

    finish_reason: str | None = None  # of the latest model call (one instance per turn)

    async def _fetch_response(self, *args: Any, **kwargs: Any) -> Any:
        self.finish_reason = None  # each call reports its own
        result = await super()._fetch_response(*args, **kwargs)  # type: ignore[call-overload]
        if isinstance(result, tuple):
            response, stream = result
            return response, _TextOnlyChunks(stream, self)
        for choice in getattr(result, "choices", None) or []:
            _text_only(choice.message)
            if getattr(choice, "finish_reason", None):
                self.finish_reason = str(choice.finish_reason)
        return result
