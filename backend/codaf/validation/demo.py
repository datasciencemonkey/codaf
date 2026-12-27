"""Reads a recorded product demo (#372): its integration points, and one checklist item at a time.

A video the gateway dropped still gets a fluent answer, so nothing here is trusted until the
input tokens show how much of the video was read (``file_tokens``). Times outside that part are
refused, because the model invented them, and "not there" needs the whole video.

Sound costs tokens too, and the reply does not say how many, so a partly read video with sound can
look longer than what was read. Missing sound never refuses an answer: when the caller says the
file has a sound track, the evidence carries ``sound_read`` (true, false, or None for not known).
"""

from __future__ import annotations

import json
import math
from typing import Annotated, Any, Literal

import httpx
from pydantic import BaseModel, Field

from codaf.validation.gateway import (
    FileTokens,
    GatewayError,
    PermanentFailure,
    Reply,
    UnusableAnswer,
    ask,
    clip,
    data_url,
    file_tokens,
    quote_untrusted,
    text_part,
)

MEDIA_TYPES = ("video/mp4", "video/quicktime", "video/webm")
MAX_POINTS = 100
MAX_MOMENTS = 20
# The gateway reads one frame a second, and each costs 73 input tokens at any size (live, 1 to
# 300 s). Sound costs about 32 a second more.
TOKENS_PER_SECOND = 73
# From this on, the sound was read too. It is under 73 + 32 because the 32 is only approximate.
TOKENS_PER_SECOND_WITH_SOUND = 100
# The frame count is the length rounded to a whole second (5.4 s is 5 frames, live), so a video
# that was read in full can look up to half a second short. This allows twice that.
READ_TOLERANCE_S = 1.0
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
    has_sound: bool | None = None,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The integration points shown, ``{start_s, what, evidence}`` each, in the model's order,
    and ``{"sound_read": ...}``, or ``{}`` unless ``has_sound``.

    Raises ``UnusableAnswer`` when the video was not read to its end or no time given is inside it,
    so an empty list always means "read, and nothing there".
    """
    _check_video(duration_s, media_type)
    reply = await ask(
        [text_part(POINTS_PROMPT), _video_part(video, media_type)],
        list[_Point],
        host=host,
        token=token,
        transport=transport,
    )
    spent = await file_tokens(
        reply, duration_s * TOKENS_PER_SECOND, host=host, token=token, transport=transport
    )
    read_s = spent.count / TOKENS_PER_SECOND
    if read_s < _half(duration_s):
        raise UnusableAnswer("video_not_read")
    if read_s + READ_TOLERANCE_S < duration_s:
        raise UnusableAnswer("video_partly_read")
    points = [
        {"start_s": p.start_s, "what": clip(p.what), "evidence": clip(p.evidence)}
        for p in reply.value
        if 0 <= p.start_s <= duration_s
    ]
    if reply.value and not points:
        raise UnusableAnswer("times_outside_video")
    sound = {}
    if has_sound:
        sound = await _sound(reply, spent, duration_s, host=host, token=token, transport=transport)
    return points[:MAX_POINTS], sound


async def match(
    video: bytes,
    duration_s: float,
    item: dict[str, Any],
    expectations: str,
    points: list[dict[str, Any]],
    *,
    media_type: str = "video/mp4",
    has_sound: bool | None = None,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, dict[str, Any]]:
    """One checklist item against one video: ``(observation, {"moments": [...]})``.

    With ``has_sound``, an answer that is not ``unusable`` also has ``sound_read`` in its evidence.

    An answer with no moment inside the part of the video that was read is ``unusable``, and so is
    ``not_found`` when any of it was not. A failed call raises.
    """
    _check_video(duration_s, media_type)
    prompt = "\n\n".join(
        [
            MATCH_PROMPT,
            f"Question: {item['question']}",
            quote_untrusted("expectations", expectations),
            quote_untrusted("integration points", json.dumps(points, default=str)),
        ]
    )
    unusable = "unusable", {"moments": []}
    try:
        reply = await ask(
            [text_part(prompt), _video_part(video, media_type)],
            _Match,
            host=host,
            token=token,
            transport=transport,
        )
        answer = reply.value
        moments = [m for m in answer.moments if _inside(m, duration_s)]
        needed_s = max((m.end_s for m in moments), default=0.0)
        if answer.answer == "not_found":
            needed_s = duration_s
        spent = await file_tokens(
            reply,
            max(needed_s, _half(duration_s)) * TOKENS_PER_SECOND,
            host=host,
            token=token,
            transport=transport,
        )
    except UnusableAnswer:
        return unusable
    read_s = spent.count / TOKENS_PER_SECOND
    if read_s < _half(duration_s):
        return unusable
    if answer.answer == "not_found" and read_s + READ_TOLERANCE_S < duration_s:
        return unusable
    end_s = min(duration_s, read_s + READ_TOLERANCE_S)
    evidence = [
        {
            "start_s": m.start_s,
            "end_s": min(m.end_s, duration_s),
            "what": clip(m.what),
            "on_screen": clip(m.on_screen),
        }
        for m in moments
        if _inside(m, end_s)
    ][:MAX_MOMENTS]
    if answer.answer == "not_found":
        evidence = []
    elif not evidence:
        return unusable
    sound = {}
    if has_sound:
        sound = await _sound(reply, spent, duration_s, host=host, token=token, transport=transport)
    return answer.answer, {"moments": evidence, **sound}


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


def _check_video(duration_s: float, media_type: str) -> None:
    number = isinstance(duration_s, int | float) and not isinstance(duration_s, bool)
    if not number or not math.isfinite(duration_s) or duration_s <= 0:
        raise PermanentFailure("invalid_duration")
    if media_type not in MEDIA_TYPES:
        raise PermanentFailure("unsupported_media_type")


def _inside(moment: _Moment, end_s: float) -> bool:
    return (
        0 <= moment.start_s <= end_s and moment.start_s <= moment.end_s <= end_s + END_TOLERANCE_S
    )


def _half(duration_s: float) -> float:
    """Less than this read means the video was dropped, not cut short. One frame at the least."""
    return max(duration_s, 1.0) / 2


async def _sound(
    reply: Reply[Any],
    spent: FileTokens,
    duration_s: float,
    *,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None,
) -> dict[str, bool | None]:
    """``{"sound_read": ...}`` for a video with a sound track. It never costs the answer.

    False when the video cost what its picture alone does. A partly read picture with sound can
    cost the same, and cannot be told apart.
    """
    with_sound = duration_s * TOKENS_PER_SECOND_WITH_SOUND
    if not spent.exact and spent.count < with_sound:
        try:
            spent = await file_tokens(
                reply, with_sound, host=host, token=token, transport=transport
            )
        except GatewayError:
            return {"sound_read": None}
        if not spent.exact:
            return {"sound_read": None}
    heard = spent.count >= with_sound
    # The frame count is rounded, so the picture alone can be half a frame off either way.
    picture_only = abs(spent.count / TOKENS_PER_SECOND - duration_s) <= 0.5
    return {"sound_read": None if heard == picture_only else heard}
