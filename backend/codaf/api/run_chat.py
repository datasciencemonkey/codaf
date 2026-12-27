"""Auto-registered owner routes for a run's worker chat (#312).

* ``POST /api/runs/{run_id}/close`` (no body, or ``{"stop_turn": true}``) → ``CloseRunReply``:
  end the run's open chat. The app makes a final push of anything new, stops that run's worker
  (its Omni host and claude, never another run's) and deletes the run's own Sandbox or frees its
  place in the shared one. While the worker is mid-reply it needs ``stop_turn: true`` (the owner
  confirmed): that reply is stopped and only what the last finished reply left is pushed.
* ``POST /api/runs/{run_id}/messages`` ``{"text": "..."}`` → ``WorkerMessageView`` (#314): post
  the owner's message to that run's own Omni session as the owner, as the task is posted. It
  waits there while the worker is busy and starts a turn while it is idle. Every message is
  recorded on the run, never with a token. Messages are owner input: they turn no guardrail off.

Close (#313) asks the worker to close the chat (``codaf.worker.chats``): it answers at once with
the chat ``closing``, and the worker finishes it on its next tick (wake): it asks the wrapper to
stop (mid-reply, that reply is stopped and adds nothing), makes the final push, then deletes the
run's own Sandbox or ends the run in the reused one, and the chat reads ``closed`` with the
reason. 404 for a run that is not the owner's; 409 for one with no open chat, or while the
worker is mid-reply without ``stop_turn``. A repeat while it is closing answers the same.

A message (#314, ``codaf.worker.messaging``) goes only to the session this install recorded for
the run's newest attempt (its id checked against the strict pattern, and never one another run
also has), after a fresh read of its status. 409 with the reason while the worker cannot take one
(starting, publishing, stopped, closing, closed, headless, an unknown session). Omnigent refusing
it, or the owner's sign-in having run out (403), is a recorded ``failed`` message with the reason.
An Idempotency-Key header makes a repeat return the first message without posting again. Guarded
like every mutating route by
``TrustBoundaryMiddleware`` (owner + JWKS + Origin + CSRF); the Path A socket never mounts
registry routers.

``chat_view`` and ``chat_rows`` compose ``ChatView`` for the Floor's run views too.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from codaf.api.views import (
    ChatView,
    CloseRunReply,
    PullRequestLink,
    Via,
    WorkerMessageView,
    WorkerReplyView,
)
from codaf.db.idempotency import extract_idempotency_key
from codaf.db.pool import request_db_connection
from codaf.worker import messaging
from codaf.worker.chats import OWNER_CLOSED, request_close

MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(tags=["runs"])

MAX_MESSAGE_CHARS = 8000
NO_OPEN_CHAT = "This run has no open chat."
EMPTY_MESSAGE = "The message is empty."
KEY_REUSED = "This Idempotency-Key already sent another message."
CLOSING = "The chat is closing: the final push, then the worker stops."
WORKER_BUSY = (
    "The worker is mid-reply. Close again to stop that reply: only what its last finished reply"
    " left is pushed."
)
_CHAT_SQL = """
    SELECT run_id, state, opened_at, closes_at, close_reason, worker_busy, last_push_at,
           push_held_reason, follow_up_prs
    FROM codaf.run_chats WHERE run_id = ANY(%s::text[])
"""
_CHAT_KEYS = ("run_id", "state", "opened_at", "closes_at", "close_reason", "worker_busy",
              "last_push_at", "push_held_reason", "follow_up_prs")


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


async def chat_rows(conn: Any, run_ids: list[str]) -> dict[str, dict[str, Any]]:
    """The ``codaf.run_chats`` rows of these runs, by run id."""
    if not run_ids:
        return {}
    cur = await conn.execute(_CHAT_SQL, (run_ids,))
    return {str(r[0]): dict(zip(_CHAT_KEYS, r, strict=True)) for r in await cur.fetchall()}


def _follow_ups(raw: Any) -> list[PullRequestLink]:
    links = []
    for item in raw if isinstance(raw, list) else []:
        url, number = (item.get("url"), item.get("number")) if isinstance(item, dict) else (
            None, None)
        if isinstance(url, str) and url.startswith("https://") and isinstance(number, int):
            links.append(PullRequestLink(url=url, number=number, state=None))
    return links


class Messaging(NamedTuple):
    """``ChatView``'s Message the worker fields (#314)."""

    blocked_reason: str | None
    latest_message: dict[str, Any] | None = None
    latest_reply: dict[str, Any] | None = None


def omni_sessions(request: Request) -> Any | None:
    """The app's own side of the runs' Omni sessions (the dispatcher's, on the owner's
    secure-code credential); None on an install whose workers are not Omni sessions."""
    resolver = getattr(getattr(request.app.state, "worker", None), "_target_resolver", None)
    return getattr(resolver, "omni_sessions", None)


def worker_reach(request: Request) -> Any:
    """``run_id -> reason | None``: the worker's last read of each session in Omni."""
    watcher = getattr(getattr(request.app.state, "worker", None), "_messages", None)
    reach = getattr(watcher, "blocked_reason", None)
    return reach if callable(reach) else (lambda _run_id: None)


def messaging_view(
    request: Request, target: messaging.MessageTarget,
    latest: tuple[dict[str, Any] | None, dict[str, Any] | None] | None, *, signed_out: bool,
) -> Messaging:
    reason = messaging.blocked_reason(
        target, signed_out=signed_out, has_omni=omni_sessions(request) is not None,
        reach=worker_reach(request)(target.run_id),
    )
    return Messaging(reason, *(latest or (None, None)))


def chat_view(chat: dict[str, Any] | None, messages: Messaging | None = None) -> ChatView:
    """``RunView.chat``: ``none`` without a chat row (headless, still on its first task, or it
    ended without one). ``messages``: Message the worker (#314); without it, disabled."""
    state = str(chat["state"]) if chat else "none"
    is_open = state == "open"
    messages = messages or Messaging(messaging.STOPPED)
    latest_message, latest_reply = messages.latest_message, messages.latest_reply
    return ChatView(
        state=state,  # type: ignore[arg-type]
        opened_at=_iso(chat["opened_at"]) if chat else None,
        closes_at=_iso(chat["closes_at"]) if chat and is_open else None,
        closed_reason=chat["close_reason"] if chat and state == "closed" else None,
        can_close=is_open,
        close_blocked_reason=None if is_open else (CLOSING if state == "closing" else NO_OPEN_CHAT),
        worker_busy=chat["worker_busy"] if chat and is_open else None,
        can_message=messages.blocked_reason is None,
        message_blocked_reason=messages.blocked_reason,
        latest_message=WorkerMessageView(**latest_message) if latest_message else None,
        latest_reply=WorkerReplyView(**latest_reply) if latest_reply else None,
        last_push_at=_iso(chat["last_push_at"]) if chat else None,
        push_held_reason=chat["push_held_reason"] if chat else None,
        follow_up_prs=_follow_ups(chat["follow_up_prs"]) if chat else [],
    )


class CloseRunRequest(BaseModel):
    """Close the run's chat."""

    model_config = ConfigDict(extra="forbid")
    stop_turn: bool = Field(
        default=False,
        description=(
            "true: the owner confirmed closing while the worker is mid-reply (ChatView"
            ".worker_busy). Without it, a close then answers 409"
        ),
    )


class WorkerMessageRequest(BaseModel):
    """A message from the owner to the run's worker."""

    model_config = ConfigDict(extra="forbid")
    # At least one character that is not whitespace (a pattern is a search, not a full match)
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS, pattern=r"\S")


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


def _wake(request: Request) -> None:
    wake = getattr(getattr(request.app.state, "worker", None), "wake", None)
    if callable(wake):
        wake()


async def _require_owned_run(request: Request, run_id: str) -> None:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            "SELECT 1 FROM codaf.runs WHERE run_id = %s AND launched_by = %s", (run_id, owner)
        )
        if await cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Run not found")


@router.post("/api/runs/{run_id}/close", response_model=CloseRunReply)
async def close_run(
    run_id: str, request: Request, body: CloseRunRequest | None = None
) -> CloseRunReply:
    await _require_owned_run(request, run_id)
    stop_turn = body is not None and body.stop_turn
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            cur = await conn.execute(
                "SELECT state, worker_busy FROM codaf.run_chats WHERE run_id = %s FOR UPDATE",
                (run_id,),
            )
            row = await cur.fetchone()
            if row is None or row[0] == "closed":
                raise HTTPException(status_code=409, detail=NO_OPEN_CHAT)
            if row[0] == "open":
                if row[1] is True and not stop_turn:
                    raise HTTPException(status_code=409, detail=WORKER_BUSY)
                await request_close(conn, [run_id], OWNER_CLOSED)
        chat = (await chat_rows(conn, [run_id])).get(run_id)
        target = await messaging.load_target(conn, run_id, _owner(request))
        latest = (await messaging.latest(conn, [run_id])).get(run_id)
    _wake(request)  # the worker closes it on its next tick
    assert target is not None
    messages = messaging_view(request, target, latest, signed_out=False)
    return CloseRunReply(run_id=run_id, chat=chat_view(chat, messages))


def _replay(sent: tuple[str, dict[str, Any]], text: str) -> WorkerMessageView:
    if sent[0] != text:
        raise HTTPException(status_code=422, detail=KEY_REUSED)
    return WorkerMessageView(**sent[1])


@router.post("/api/runs/{run_id}/messages", response_model=WorkerMessageView)
async def message_worker(
    run_id: str, body: WorkerMessageRequest, request: Request
) -> WorkerMessageView:
    return await post_worker_message(
        request, run_id, body.text, extract_idempotency_key(request), via="app")


async def post_worker_message(
    request: Request, run_id: str, raw_text: str, key: str | None = None, *,
    via: Via, mcp_client: str | None = None,
) -> WorkerMessageView:
    """Message the worker (#314): the owner's run only, its own session only, recorded. Also
    the MCP ``message_worker`` tool's path (#344), recorded ``via`` mcp with the client's
    self-reported name (#346). Raises ``HTTPException`` with the reason."""
    text = messaging.clean_text(raw_text)
    if text is None:
        raise HTTPException(status_code=422, detail=EMPTY_MESSAGE)
    if not messaging.fits_omni(text):
        raise HTTPException(status_code=422, detail=messaging.TOO_LONG)
    sessions = omni_sessions(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        target = await messaging.load_target(conn, run_id, _owner(request))
        if target is None:
            raise HTTPException(status_code=404, detail="Run not found")
        sent = await messaging.message_by_key(conn, run_id, key) if key else None
        if sent is not None:
            return _replay(sent, text)  # nothing is posted again
        reason = messaging.blocked_reason(target, has_omni=sessions is not None)
        if reason is not None:
            raise HTTPException(status_code=409, detail=reason)
        message_id = await messaging.record(conn, target, _owner(request), text, key,
                                            via=via, mcp_client=mcp_client)
        if message_id is None:  # a repeat of this key raced the first
            sent = await messaging.message_by_key(conn, run_id, str(key))
            assert sent is not None
            return _replay(sent, text)
    # Outside the connection: the post waits on Omnigent (at most its 30 s timeout)
    outcome = await messaging.deliver(sessions, target, text)
    async with request_db_connection(request) as conn:
        view = await messaging.settle_post(conn, message_id, outcome)
    if view is None:
        raise HTTPException(status_code=404, detail="Run not found")
    watcher = getattr(getattr(request.app.state, "worker", None), "_messages", None)
    if watcher is not None:
        watcher.posted(run_id, outcome)  # the bubble's reach now, and an early delivery read
    _wake(request)
    return WorkerMessageView(**view)
