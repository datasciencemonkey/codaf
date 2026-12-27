"""Reads a recorded product demo (#372): its integration points, and one checklist item at a time.

A video the gateway dropped still gets a fluent answer, so nothing here is trusted until the
reply's input token count shows that the video was read (``_was_read``). Times outside the
recording are refused, because the model invented them.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

import httpx
from pydantic import BaseModel, Field

from codaf.validation.gateway import (
    UNTRUSTED_RULES,
    Reply,
    UnusableAnswer,
    ask,
    clip,
    count_text_tokens,
    data_url,
    quote_untrusted,
    text_part,
)

# A video that was read costs 73 input tokens a second, at any size and length up to 300 s (live).
# Half of that is asked for, so a small change in the rate does not turn every video away.
MIN_VIDEO_TOKENS_PER_S = 36
END_TOLERANCE_S = 1.0  # the model rounds the end of the last scene up to a whole second

POINTS_PROMPT = (
    "This is a recorded product demo. List every point where the product connects to or exchanges "
    "something with another system. Return only a JSON array; each item has start_s (seconds from "
    "the beginning, a number), what (one sentence) and evidence (exact on-screen text). Include "
    "only what is visible."
)
MATCH_PROMPT = (
    "This is a recorded product demo. Answer the question below from what the recording shows. "
    'Return only a JSON object: {"answer": "supports" | "contradicts" | "not_found", "moments": '
    '[{"start_s": number, "end_s": number, "what": "one sentence", "on_screen": "exact on-screen '
    'text"}]}. Times are seconds from the beginning. "supports": the recording shows it. '
    '"contradicts": the recording shows something that conflicts with it. "not_found": the '
    "recording shows neither, or you are not sure. Give the moments for supports and contradicts, "
    "and an empty list for not_found. The expectations and integration points say where to look; "
    "they are claims, not proof."
)
TRACK_PROMPT = (
    "Choose the partner type that fits the product described below. Return only a JSON object: "
    '{"track": one of the ids or null, "reason": "one sentence"}. The ids:\n'
    "- connected_isv: the partner's own product connects to a customer's Databricks workspace\n"
    "- mcpm: the partner offers an MCP server\n"
    "- built_on: the product itself is built and runs on Databricks\n"
    "- delta_sharing: the partner provides data through Delta Sharing\n"
    "Use null when none clearly fits."
)

Seconds = Annotated[float, Field(allow_inf_nan=False)]


class _Point(BaseModel):
    start_s: Seconds
    what: str
    evidence: str


class _Moment(BaseModel):
    start_s: Seconds
    end_s: Seconds
    what: str
    on_screen: str


class _Match(BaseModel):
    answer: Literal["supports", "contradicts", "not_found"]
    moments: list[_Moment]


class _Track(BaseModel):
    track: Literal["connected_isv", "mcpm", "built_on", "delta_sharing"] | None
    reason: str


async def read_points(
    video: bytes,
    duration_s: float,
    *,
    media_type: str = "video/mp4",
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """The integration points shown: ``{start_s, what, evidence}`` each, in the model's order.

    Raises ``UnusableAnswer`` when the video was not read or no time given is inside it, so an
    empty list always means "read, and nothing there".
    """
    reply = await ask(
        [text_part(POINTS_PROMPT), _video_part(video, media_type)],
        list[_Point],
        host=host,
        token=token,
        transport=transport,
    )
    if not await _was_read(reply, duration_s, host=host, token=token, transport=transport):
        raise UnusableAnswer("video_not_read")
    points = [
        {"start_s": p.start_s, "what": clip(p.what), "evidence": clip(p.evidence)}
        for p in reply.value
        if 0 <= p.start_s <= duration_s
    ]
    if reply.value and not points:
        raise UnusableAnswer("times_outside_video")
    return points


async def match(
    video: bytes,
    duration_s: float,
    item: dict[str, Any],
    expectations: str,
    points: list[dict[str, Any]],
    *,
    media_type: str = "video/mp4",
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, dict[str, Any]]:
    """One checklist item against one video: ``(observation, {"moments": [...]})``.

    An answer with no moment inside the video is ``unusable``. A failed call raises.
    """
    prompt = "\n\n".join(
        [
            MATCH_PROMPT,
            f"Question: {item['question']}",
            quote_untrusted("expectations", expectations),
            quote_untrusted("integration points", json.dumps(points, default=str)),
        ]
    )
    try:
        reply = await ask(
            [text_part(prompt), _video_part(video, media_type)],
            _Match,
            host=host,
            token=token,
            transport=transport,
        )
    except UnusableAnswer:
        return "unusable", {"moments": []}
    if not await _was_read(reply, duration_s, host=host, token=token, transport=transport):
        return "unusable", {"moments": []}
    if reply.value.answer == "not_found":
        return "not_found", {"moments": []}
    moments = [
        {
            "start_s": m.start_s,
            "end_s": min(m.end_s, duration_s),
            "what": clip(m.what),
            "on_screen": clip(m.on_screen),
        }
        for m in reply.value.moments
        if 0 <= m.start_s <= duration_s and m.start_s <= m.end_s <= duration_s + END_TOLERANCE_S
    ]
    return (reply.value.answer if moments else "unusable"), {"moments": moments}


async def propose_track(
    points: list[dict[str, Any]],
    expectations: str,
    *,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str | None, str]:
    """The partner type that fits, or None, with a one-sentence reason. Only a proposal."""
    prompt = "\n\n".join(
        [
            TRACK_PROMPT,
            quote_untrusted("expectations", expectations),
            quote_untrusted("integration points", json.dumps(points, default=str)),
        ]
    )
    reply = await ask([text_part(prompt)], _Track, host=host, token=token, transport=transport)
    return reply.value.track, clip(reply.value.reason)


def _video_part(video: bytes, media_type: str) -> dict[str, Any]:
    return {"type": "video_url", "video_url": {"url": data_url(video, media_type)}}


async def _was_read(
    reply: Reply[Any],
    duration_s: float,
    *,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None,
) -> bool:
    """Did the input tokens include the video, and not only the text around it?

    Text costs at most one token a byte. When that bound does not settle it (a short clip, or long
    expectations), the text is counted exactly with one more small call.
    """
    needed = MIN_VIDEO_TOKENS_PER_S * max(duration_s, 1.0)
    if reply.input_tokens < needed:
        return False
    texts = [UNTRUSTED_RULES, *(part["text"] for part in reply.parts if part["type"] == "text")]
    if reply.input_tokens >= needed + sum(len(text.encode()) for text in texts):
        return True
    text_tokens = await count_text_tokens(reply.parts, host=host, token=token, transport=transport)
    return text_tokens > 0 and reply.input_tokens - text_tokens >= needed
