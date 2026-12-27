"""Auto-registered Floorplan run stream: a run's activity as the contract's frames (#220).

``GET /api/floor/runs/{run_id}/stream`` (``text/event-stream``) sends ``run_event`` frames
(``RunEventView``, ``shared/events.schema.json``) and ends with one ``run_end`` (``RunEndView``).
It reads exactly what the legacy ``/api/runs/{id}/stream`` reads (``runs.tail_run_events``):
the run folder's ``events.jsonl`` lines (SSE id ``f:<line>``) and the run's ``codaf.events`` rows
(SSE id ``<event_id>``), resumed from ``Last-Event-ID``. A run that does not exist ends at once
with ``run_end`` and ``state: null``: an ``EventSource`` cannot see a 404, it only retries.

The signature also declares the open-chat frames (#312): ``pr_updated``, ``chat_closed``,
``worker_message`` and ``worker_reply``. While the run's chat is open or closing
(``RunView.chat.state``), the stream does not end when the run ships: it keeps carrying the
worker's activity and these frames, and ``run_end`` comes only after ``chat_closed``. Each chat
frame is a ``codaf.events`` row, so its SSE id is ``<event_id>`` and ``Last-Event-ID`` resumes
it like any other row. A new frame goes at the end of the yield union: the compat check takes
only an appended member as additive. Since #313 the worker writes the ``pr_updated`` rows (each
update to the PR, the first publish included) and ``chat_closed`` (with the close, so it always
precedes ``run_end``); a row whose data does not fit its frame goes out as a ``run_event``.
Since #314 each state a message to the worker reaches is a ``worker_message`` row (the route's
when it is posted, the worker's when it arrives or fails) and each new reply a ``worker_reply``
row (the worker's only; untrusted text, folded and clipped as the bubble shows it).

The legacy route keeps its frames for the old UI until the Floor becomes the default (S9): both
streams name their activity frame ``run_event``, so one stream cannot carry both shapes without
the old UI showing every line twice.

Every line is untrusted (agent- or repo-written): ``text`` is plain text, capped, and the
guardrail mark is a convenience read from the same hook records the run results use, with the
judge's block band applied (a score at or above it is a block whatever the record says).
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from codaf.api.runs import (
    TailEnd,
    TailLine,
    TailRow,
    judge_flags_and_totals,
    listed_judge_flags,
    tail_run_events,
)
from codaf.api.views import (
    ChatClosedView,
    PrUpdatedView,
    PullRequestLink,
    RunEndView,
    RunEventView,
    UpdateSummary,
    WorkerMessageView,
    WorkerReplyView,
)
from codaf.execution.run_results import JUDGE_FLAG_OUTCOMES
from codaf.worker import messaging

logger = logging.getLogger(__name__)
MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(tags=["floorplan"])

TEXT_CHARS = 2000
KIND_CHARS = 64
Guardrail = Literal["hook_denied", "judge_blocked", "judge_flagged"]
# What the workstation's transcript reader shows first (`components/RunsPanel.tsx`), so the
# old screen and the Floor say the same thing about a line
_TEXT_KEYS = ("text", "message", "result", "summary", "question", "reason", "detail", "error")
_META_KEYS = frozenset({"type", "event_id", "source", "data", "at", "ts", "timestamp", "time"})
_TIME_KEYS = ("at", "ts", "timestamp", "time")
_MAX_EPOCH_MS = 1e14  # past year 5000 in milliseconds: no real line time is larger


def _cap(text: str) -> str:
    return text[:TEXT_CHARS]


def _picked_text(obj: dict[str, Any]) -> str | None:
    for key in _TEXT_KEYS:
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    # Claude stream-json: {"type": "assistant", "message": {"content": [{"text": ...}]}}
    message = obj.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), list):
        parts = [
            p["text"].strip()
            for p in message["content"]
            if isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"].strip()
        ]
        if parts:
            return " ".join(parts)
    command = obj.get("command")
    if isinstance(command, str) and command.strip():
        return f"$ {command.strip()}"
    return None


def _rest_json(obj: dict[str, Any]) -> str:
    rest = {k: v for k, v in obj.items() if k not in _META_KEYS}
    return json.dumps(rest, separators=(",", ":"), ensure_ascii=False) if rest else ""


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _results_line(data: dict[str, Any]) -> tuple[str | None, Guardrail | None]:
    """A ``run_results`` row: what its guardrails did, in the Floor's words, and the worst."""
    _flags, flags_total, blocked_total = judge_flags_and_totals(data)
    listed = data.get("hook_denials")
    total = data.get("hook_denials_total")
    denials = max(
        total if isinstance(total, int) and not isinstance(total, bool) else 0,
        len(listed) if isinstance(listed, list) else 0,
    )
    flagged = flags_total - blocked_total
    words = [
        *([f"{_plural(denials, 'command')} blocked"] if denials else []),
        *([f"{_plural(blocked_total, 'piece')} of content blocked"] if blocked_total else []),
        *([f"{_plural(flagged, 'piece')} of content flagged, not blocked"] if flagged else []),
    ]
    if blocked_total:
        worst: Guardrail | None = "judge_blocked"
    elif denials:
        worst = "hook_denied"
    elif flagged:
        worst = "judge_flagged"
    else:
        worst = None
    return (" · ".join(words) or None), worst


def _hook_guardrail(record: dict[str, Any]) -> Guardrail | None:
    """A pf-guard or pf-judge record in ``events.jsonl`` (``execution/run_results.py``)."""
    if record.get("hook") == "pf-guard" and record.get("decision") == "deny":
        return "hook_denied"
    if record.get("hook") != "pf-judge":
        return None
    outcome = record.get("outcome") if isinstance(record.get("outcome"), str) else None
    if outcome not in JUDGE_FLAG_OUTCOMES and record.get("blocked") is not True:
        return None
    [checked] = listed_judge_flags(
        {"judge_flags": [{"tool": record.get("tool"), "probability": record.get("probability"),
                          "blocked": record.get("blocked") is True
                          or outcome == "injection_blocked"}]}
    )
    return "judge_blocked" if checked["blocked"] else "judge_flagged"


def _line_time(record: dict[str, Any]) -> str:
    """The line's own time as ISO 8601 (an ISO string, or epoch seconds or milliseconds), else
    empty: agent-written, so anything else is dropped rather than passed on."""
    for key in _TIME_KEYS:
        value = record.get(key)
        try:
            if isinstance(value, str) and value.strip():
                return datetime.fromisoformat(value.strip()[:64]).isoformat()
            if isinstance(value, int | float) and not isinstance(value, bool):
                if 0 < value < _MAX_EPOCH_MS:
                    seconds = value / 1000 if value >= 1e12 else value
                    return datetime.fromtimestamp(seconds, UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            continue
    return ""


def line_view(line: TailLine) -> RunEventView:
    """One ``events.jsonl`` line (``safe_iter_event_lines`` makes every line a JSON object)."""
    record = json.loads(line.line)
    kind = record.get("type") if isinstance(record.get("type"), str) else None
    guardrail = _hook_guardrail(record)
    if guardrail is not None:
        kind = kind or str(record.get("hook"))
        tool = record.get("tool") if isinstance(record.get("tool"), str) else None
        # The judge's own detail text is never shown, only the tool whose output it judged
        text = (tool or "") if record.get("hook") == "pf-judge" else _picked_text(record) or ""
    else:
        text = _picked_text(record)
        if text is None:
            value = record.get("value")
            text = _rest_json(record) if value is None else json.dumps(value, ensure_ascii=False)
    return RunEventView(
        seq=line.seq,
        at=_line_time(record),
        kind=(kind or "line").strip()[:KIND_CHARS] or "line",
        text=_cap(text),
        guardrail=guardrail,
    )


def row_view(row: TailRow) -> RunEventView:
    """One ``codaf.events`` row."""
    text: str | None = None
    guardrail: Guardrail | None = None
    if row.type == "run_results" and row.source == "run_folder":
        text, guardrail = _results_line(row.data)
    if text is None:
        text = _picked_text(row.data)
    if text is None:
        text = json.dumps(row.data, ensure_ascii=False) if row.data else ""
    return RunEventView(
        seq=row.event_id,
        at=row.at.isoformat() if row.at else "",
        kind=row.type[:KIND_CHARS],
        text=_cap(text),
        guardrail=guardrail,
    )


ChatFrame = PrUpdatedView | ChatClosedView | WorkerMessageView | WorkerReplyView


def _chat_frame(run_id: str, row: TailRow) -> tuple[str, ChatFrame] | None:
    """The open-chat frame a row is (#313, #314), or None to send it as a ``run_event``."""
    if row.type == "worker_message" and row.source in {"human", "worker"}:
        try:  # an event written before #346 names no source: it reads null
            message = WorkerMessageView.model_validate(
                {"via": None, "mcp_client": None, **row.data}
                if isinstance(row.data, dict) else row.data
            )
        except ValueError:
            return None
        return ("worker_message", message) if message.run_id == run_id else None
    if row.type == "worker_reply" and row.source == "worker":
        reply = messaging.reply_view(run_id, row.data)
        return None if reply is None else ("worker_reply", WorkerReplyView(**reply))
    if row.source != "worker" or row.type not in {"pr_updated", "chat_closed"}:
        return None
    at = row.at.isoformat() if row.at else ""
    try:
        if row.type == "chat_closed":
            return "chat_closed", ChatClosedView(
                run_id=run_id, at=at, reason=str(row.data["reason"])[:1000]
            )
        pr = row.data["pr"]
        return "pr_updated", PrUpdatedView(
            run_id=run_id, at=at,
            pr=PullRequestLink(url=str(pr["url"]), number=int(pr["number"]), state=None),
            update=UpdateSummary.model_validate(row.data["update"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


@router.get("/api/floor/runs/{run_id}/stream", response_class=EventSourceResponse)
async def stream_floor_run(
    run_id: str, request: Request
) -> AsyncIterator[
    RunEventView | RunEndView | PrUpdatedView | ChatClosedView | WorkerMessageView | WorkerReplyView
]:
    async for item in tail_run_events(request, run_id):
        if item is None:
            yield ServerSentEvent(comment="keepalive")  # type: ignore[misc]
            continue
        if isinstance(item, TailEnd):
            yield ServerSentEvent(  # type: ignore[misc]
                data=RunEndView(run_id=run_id, state=item.state), event="run_end"
            )
            return
        frame = None if isinstance(item, TailLine) else _chat_frame(run_id, item)
        if frame is not None:  # #313: an update to the PR or the chat's close; #314: messages
            yield ServerSentEvent(data=frame[1], event=frame[0], id=str(item.event_id))  # type: ignore[misc]
            continue
        is_line = isinstance(item, TailLine)
        seq, sse_id = (
            (item.seq, f"f:{item.seq}") if is_line else (item.event_id, str(item.event_id))
        )
        try:
            view = line_view(item) if isinstance(item, TailLine) else row_view(item)
        except Exception as exc:  # a line of a shape nobody foresaw never ends the stream
            logger.warning("Run %s line %s not readable (%s)", run_id, sse_id, type(exc).__name__)
            view = RunEventView(seq=seq, at="", kind="line", text="", guardrail=None)
        yield ServerSentEvent(data=view, event="run_event", id=sse_id)  # type: ignore[misc]
