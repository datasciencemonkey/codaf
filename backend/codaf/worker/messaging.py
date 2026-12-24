"""Message the worker (#314): the owner's messages to a run's own Omni session.

The bubble on the Floor posts to ``POST /api/runs/{run_id}/messages`` (``api/run_chat.py``). The
app posts the text to that run's own session as the owner, the way the wrapper posts the task
(``OmniSessions.post_message``: the wrapper's ``message_event``, the session id checked against
its strict pattern, and only ever the id this install recorded for the run's attempt). While the
worker is busy the message waits in its turn; while it is idle it starts one (live, #311).

**Delivered and the latest reply come from the run's Claude transcript in the Sandbox**, because
Omnigent cannot say either here (#311: ``/items`` holds no messages and ``pending_inputs`` never
clears under ``allowManagedHooksOnly``). ``TRANSCRIPT_PY`` runs with the root-owned
``/usr/bin/python3 -I -S`` (nothing from the home is imported) and reads the newest transcripts of
the run's repo: a message taken while idle is a ``user`` record, one taken mid-turn a
``queued_command`` attachment. Each message is matched in the order it was sent, to a prompt
recorded after it was sent, and each prompt answers one message only. The latest reply is the last
assistant text. All of it is agent-writable: the reply is untrusted text, shown as such and never
read as an instruction to the app, and a forged "delivered" only misleads about the worker's own
input.

Every message is a ``codaf.worker_messages`` row (who, run, text, when, state), never with a
token, and each state it reaches is a ``worker_message`` event; each new reply is a
``worker_reply`` event. Both are frames on the run stream.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from codaf.db.pool import acquire_connection
from codaf.execution import omni
from codaf.execution.sandbox import WORK_ROOT
from codaf.interfaces.credentials import CredentialUnavailableError
from codaf.interfaces.sandbox import SandboxClientError, SandboxState
from codaf.interfaces.worker import WORKER_USER

if TYPE_CHECKING:
    from codaf.api.views import Via
    from codaf.worker.loop import FactoryWorker

logger = logging.getLogger(__name__)

MESSAGE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
MESSAGE_POLL_SECONDS = 15.0  # each live worker's Omni status, and its transcript when due
DELIVERY_TIMEOUT = timedelta(minutes=10)  # Claude records a message within seconds (#311)
REPLY_WATCH = timedelta(minutes=30)  # the reply is read this long after the newest message
RECHECK_FAILED = timedelta(hours=1)  # a message that timed out can still arrive this long
MATCH_WINDOW = timedelta(hours=24)  # the Sandbox's own cap: no message is older in a chat
MATCH_LIMIT = 20  # the newest messages matched in one read (each an argv item)
REACH_STALE_SECONDS = 120.0  # an older read of Omni says nothing
TRANSCRIPT_EXEC_SECONDS = 20
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")  # a run's work dir in the Sandbox

# Why Message the worker is disabled, or why a message failed: app-written, plain words
STARTING = "The worker is starting. You can message it once it's working."
FINISHING = (
    "The worker finished its task and PartyFact is publishing it. You can message it once the"
    " chat opens."
)
STOPPED = "The worker has stopped, so it can't take messages."
CHAT_CLOSING = "The chat is closing, so the worker can't take messages."
CHAT_CLOSED = "The chat is closed, so the worker can't take messages."
HEADLESS = "This run's worker isn't an Omni session, so it can't take messages."
NO_OMNI = "This app doesn't run its workers in Omni, so they can't take messages."
UNKNOWN_SESSION = "PartyFact can't tell which Omni session is this worker's, so it sends nothing."
SIGN_IN = "Sign in again to message the worker"
OMNI_UNREACHABLE = "Omni can't be reached right now, so the worker can't take messages."
WORKER_OFFLINE = "The worker is offline in Omni, so it can't take messages."
SESSION_GONE = "Omni no longer has this worker's session, so it can't take messages."
WORKER_PROMPTED = (
    "The worker is waiting on a prompt in Omni. Answer it there, then message it here."
)
UNSURE = (
    "Omni didn't answer, so PartyFact can't tell whether the message arrived. It shows as"
    " delivered if it did: wait a minute before you send it again."
)
TOO_LONG = "The message is too long for Omni: keep it under 8,000 characters."
BETWEEN_TURNS = (
    "The worker isn't working on its task right now (it is starting, or has just finished)."
    " Try again in a moment."
)
NOT_TAKEN = "Omni didn't take the message (HTTP {status}). Try again."
NOT_PICKED_UP = (
    "The worker hasn't picked it up after 10 minutes. Check the chat in Omni, or send it again."
)
STOPPED_BEFORE = "The worker stopped before PartyFact saw the message arrive."
# Claude's interactive input reads these first characters as a command, bash mode or a memory
# note (as omni_task_message avoids for the task): such a message goes as plain text after this
OWNER_PREFIX = "Message from the owner: "
_COMMAND_STARTS = frozenset("/!#")
OMNI_MESSAGE_MAX_CHARS = 8000  # Omnigent's cap on a pasted message (codaf_wrapper, #217)
_BUSY = frozenset({"running", "waiting"})  # Omnigent's session status while a turn runs
REPLY_MAX_CHARS = 240  # WorkerReplyView.text: the start of the reply
REPLY_CLOCK_SKEW = timedelta(minutes=5)
CLAUDE_PROJECTS = f"/home/{WORKER_USER}/.claude/projects"
SANDBOX_PYTHON = "/usr/bin/python3"  # root-owned in the image
TRANSCRIPT_TAG = "pf-messages"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# Run in the Sandbox as the worker's user: stdlib only, every input an argv item.
# argv: tag, the projects root, the run's repo, then (message id, sent epoch, posted text) each.
TRANSCRIPT_PY = r"""
import datetime, json, os, re, stat, sys
TAIL, FILES, SKEW = 4 << 20, 4, 30.0

def norm(text):
    return " ".join(text.split())

def when(value):
    try:
        return datetime.datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None

def records(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return
    with os.fdopen(fd, "rb") as fh:
        start = max(0, os.fstat(fh.fileno()).st_size - TAIL)
        fh.seek(start)
        data = fh.read(TAIL)
    if start:
        cut = data.find(b"\n")
        data = data[cut + 1:] if cut >= 0 else b""
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(rec, dict):
            yield rec

def texts(content):
    if not isinstance(content, list):
        return None
    out = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(out) if out and all(isinstance(t, str) for t in out) else None

def prompt(rec):
    if rec.get("type") == "attachment":
        att = rec.get("attachment")
        if (isinstance(att, dict) and att.get("type") == "queued_command"
                and att.get("commandMode") == "prompt" and isinstance(att.get("prompt"), str)):
            return att["prompt"]
        return None
    if rec.get("type") != "user" or rec.get("isMeta") is True:
        return None
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return content if isinstance(content, str) else texts(content)

def reply(rec):
    msg = rec.get("message")
    if rec.get("type") != "assistant" or not isinstance(msg, dict):
        return None
    text = (texts(msg.get("content")) or "").strip()
    return text or None

projects, repo, wanted = sys.argv[2], sys.argv[3], sys.argv[4:]
project = os.path.join(projects, re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(repo)))
found = []
try:
    names = os.listdir(project)
except OSError:
    names = []
for name in names:
    path = os.path.join(project, name)
    try:
        st = os.lstat(path)
    except OSError:
        continue
    if name.endswith(".jsonl") and stat.S_ISREG(st.st_mode):
        found.append((st.st_mtime, path))
prompts, last = [], None
for _, path in sorted(found)[-FILES:]:
    for rec in records(path):
        text = prompt(rec)
        if text is not None:
            prompts.append((when(rec.get("timestamp")), norm(text)))
        elif reply(rec) is not None:
            last = [reply(rec)[:2000], str(rec.get("timestamp") or "")[:64]]
delivered, cursor = [], 0
for i in range(0, len(wanted) - len(wanted) % 3, 3):
    mid, sent, text = wanted[i], float(wanted[i + 1]), norm(wanted[i + 2])
    for j in range(cursor, len(prompts)):
        at, got = prompts[j]
        if at is not None and at < sent - SKEW:
            continue
        if got == text or (len(text) >= 16 and text in got):
            delivered.append(mid)
            cursor = j + 1
            break
print(json.dumps({"delivered": delivered, "reply": last}))
"""


@dataclass(frozen=True, slots=True)
class WorkerReply:
    """The worker's latest reply: untrusted text, whitespace folded, clipped."""

    text: str
    at: datetime | None


@dataclass(frozen=True, slots=True)
class TranscriptRead:
    delivered: frozenset[str]
    reply: WorkerReply | None


def transcript_argv(
    repo_dir: str, messages: list[tuple[str, float, str]], *, projects_root: str = CLAUDE_PROJECTS
) -> list[str]:
    """The exec that reads the run's transcript: ``messages`` are (id, sent epoch, posted text),
    oldest first."""
    argv = [SANDBOX_PYTHON, "-I", "-S", "-c", TRANSCRIPT_PY, TRANSCRIPT_TAG, projects_root,
            repo_dir]
    for message_id, sent, text in messages:
        argv += [message_id, repr(float(sent)), text]
    return argv


def clip_reply(text: str) -> str | None:
    """Untrusted reply text for the bubble: control characters dropped, whitespace folded to
    single spaces, at most ``REPLY_MAX_CHARS``."""
    folded = " ".join(_CONTROL.sub(" ", text).split())
    if len(folded) > REPLY_MAX_CHARS:
        folded = folded[: REPLY_MAX_CHARS - 1].rstrip() + "…"
    return folded or None


def _reply_time(value: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value)[:64]) if value else None
    except ValueError:
        return None
    if at is None or at.tzinfo is None:
        return None
    # Agent-written: a time well in the future is not one (a little ahead is clock skew)
    return at if at <= datetime.now(UTC) + REPLY_CLOCK_SKEW else None


def read_transcript_output(stdout: str) -> TranscriptRead | None:
    """What ``TRANSCRIPT_PY`` printed, or None when it is not its answer."""
    try:
        data = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("delivered"), list):
        return None
    delivered = frozenset(
        m for m in data["delivered"] if isinstance(m, str) and MESSAGE_ID_RE.fullmatch(m)
    )
    raw = data.get("reply")
    reply = None
    if isinstance(raw, list) and len(raw) == 2 and isinstance(raw[0], str):
        text = clip_reply(raw[0])
        reply = WorkerReply(text, _reply_time(raw[1])) if text else None
    return TranscriptRead(delivered, reply)


def clean_text(text: str) -> str | None:
    """The owner's text as it is sent and kept: NUL and the other control characters but tab
    and newline dropped (an argv item and a Postgres text cannot hold NUL), trimmed; None when
    nothing is left."""
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text).strip()
    return cleaned or None


def posted_text(text: str) -> str:
    """What the worker's session receives: the owner's text, or, when Claude would read its
    first character as a command (``/``, ``!``, ``#``), the same text after ``OWNER_PREFIX``."""
    stripped = text.strip()
    return OWNER_PREFIX + stripped if stripped[:1] in _COMMAND_STARTS else stripped


def fits_omni(text: str) -> bool:
    """Omnigent takes the posted text whole (a longer paste is refused or cut)."""
    return len(posted_text(text)) <= OMNI_MESSAGE_MAX_CHARS


# --- the run's own session ------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class MessageTarget:
    """A run and its newest Sandbox attempt, as this install recorded them: the only session a
    message to this run ever goes to."""

    run_id: str
    run_state: str
    team_id: str
    launched_by: str
    factory_id: str
    chat_state: str | None
    attempt_state: str | None
    attempt_ended: bool
    sandbox_id: str | None
    attempt_id: str | None
    host_id: str | None
    session_id: str | None
    chat_is_this_attempt: bool = True
    session_shared: bool = False
    worker_busy: bool | None = None  # the open chat's (ChatView.worker_busy)
    sandbox_shared: bool = False  # #348: other runs' live attempts are in the same Sandbox

    @property
    def working(self) -> bool:
        """On its first task (no chat yet)."""
        return self.chat_state is None and self.run_state == "running"

    @property
    def repo_dir(self) -> str | None:
        return f"{WORK_ROOT}/{self.run_id}/repo" if _RUN_ID_RE.fullmatch(self.run_id) else None


_TARGET_SQL = """
    SELECT r.run_id, r.state, r.team_id, r.launched_by, r.factory_id, c.state,
           a.state, (a.ended_at IS NOT NULL OR a.deleted_at IS NOT NULL), a.sandbox_id,
           a.attempt_id, a.omni_host_id, a.omni_session_id,
           c.run_id IS NULL OR (c.sandbox_id = a.sandbox_id AND c.attempt_id = a.attempt_id),
           EXISTS (
               SELECT 1 FROM codaf.sandbox_attempts o
               WHERE o.omni_session_id = a.omni_session_id AND o.run_id <> r.run_id
           ),
           c.worker_busy,
           EXISTS (
               SELECT 1 FROM codaf.worker_messages m
               WHERE m.run_id = r.run_id AND m.state = 'sent'
           ),
           EXISTS (
               SELECT 1 FROM codaf.sandbox_attempts o
               WHERE o.sandbox_id = a.sandbox_id AND o.run_id <> r.run_id
                 AND o.ended_at IS NULL AND o.deleted_at IS NULL
           )
    FROM codaf.runs r
    LEFT JOIN LATERAL (
        SELECT sa.state, sa.ended_at, sa.deleted_at, sa.sandbox_id, sa.attempt_id,
               sa.omni_host_id, sa.omni_session_id
        FROM codaf.sandbox_attempts sa WHERE sa.run_id = r.run_id
        ORDER BY sa.created_at DESC LIMIT 1
    ) a ON TRUE
    LEFT JOIN codaf.run_chats c ON c.run_id = r.run_id
"""


def _target(row: Any) -> MessageTarget:
    return MessageTarget(
        run_id=str(row[0]), run_state=str(row[1]), team_id=str(row[2]),
        launched_by=str(row[3]), factory_id=str(row[4]), chat_state=row[5],
        attempt_state=row[6], attempt_ended=bool(row[7]), sandbox_id=row[8], attempt_id=row[9],
        host_id=row[10], session_id=row[11], chat_is_this_attempt=bool(row[12]),
        session_shared=bool(row[13]), worker_busy=row[14], sandbox_shared=bool(row[16]),
    )


async def load_target(conn: Any, run_id: str, owner: str) -> MessageTarget | None:
    """The owner's run with its newest attempt and chat; None when it is not the owner's."""
    cur = await conn.execute(_TARGET_SQL + " WHERE r.run_id = %s AND r.launched_by = %s",
                             (run_id, owner))
    row = await cur.fetchone()
    return None if row is None else _target(row)


async def load_targets(conn: Any, run_ids: list[str]) -> dict[str, MessageTarget]:
    """The same for the runs the Floor shows (one read), so the bubble and the route agree."""
    if not run_ids:
        return {}
    cur = await conn.execute(_TARGET_SQL + " WHERE r.run_id = ANY(%s::text[])", (run_ids,))
    return {str(row[0]): _target(row) for row in await cur.fetchall()}


def blocked_reason(
    target: MessageTarget, *, signed_out: bool = False, has_omni: bool = True,
    reach: str | None = None,
) -> str | None:
    """Why this run's worker cannot take a message now, in plain words; None when it can.
    ``reach`` is the worker's last read of the session in Omni (``MessageWatcher``)."""
    if target.chat_state == "closing":
        return CHAT_CLOSING
    if target.chat_state == "closed":
        return CHAT_CLOSED
    if target.chat_state != "open":
        if target.run_state in {"queued", "dispatched"}:
            return STARTING
        if target.run_state == "publishing":
            return FINISHING
        if target.run_state != "running" or target.attempt_ended:
            return STOPPED
        if target.attempt_state in {None, "created", "prepared"}:
            return STARTING
        if target.host_id is None:
            return HEADLESS
        if target.session_id is None:
            return STARTING
        if target.attempt_state != "launched":
            return STOPPED
    if (
        target.host_id is None or target.session_id is None or target.session_shared
        or not target.chat_is_this_attempt
        or not omni.HOST_ID_RE.fullmatch(target.host_id)
        or not omni.SESSION_ID_RE.fullmatch(target.session_id)
    ):
        return UNKNOWN_SESSION
    if not has_omni:
        return NO_OMNI
    if signed_out:
        return SIGN_IN
    return reach


def _call_reason(exc: omni.OmniCallError) -> str:
    if exc.kind == "signed_out":
        return SIGN_IN
    if exc.kind == "gone":
        return SESSION_GONE
    if exc.kind == "unreachable":
        return OMNI_UNREACHABLE
    if exc.kind == "invalid":
        return UNKNOWN_SESSION
    return NOT_TAKEN.format(status=exc.status)


def status_reason(snapshot: dict[str, Any], target: MessageTarget) -> str | None:
    """What the session's Omnigent status says about messaging its worker; None: it can."""
    if snapshot.get("host_id") not in (None, target.host_id):
        return UNKNOWN_SESSION  # not on this run's host
    if snapshot.get("host_online") is False:
        return WORKER_OFFLINE
    # #332: an open chat whose runner alone went away (a crash, or the owner's Stop in Omni)
    # takes a message: Omnigent relaunches the runner for it, and the session's stored --resume
    # keeps the conversation (live). On the first task the wrapper fails the attempt instead.
    if snapshot.get("runner_online") is False and target.chat_state != "open":
        return WORKER_OFFLINE
    if snapshot.get("blocked_on"):
        return WORKER_PROMPTED  # parked on a terminal prompt: a message would answer it
    if target.working and snapshot.get("status") not in _BUSY:
        return BETWEEN_TURNS  # before the task is posted, a message would come first
    return None


async def reach(sessions: omni.OmniSessions, target: MessageTarget) -> str | None:
    """Read the session's status now: why its worker cannot take a message, or None."""
    assert target.host_id is not None and target.session_id is not None
    try:
        snapshot = await sessions.session_status(target.host_id, target.session_id)
    except omni.OmniCallError as exc:
        return _call_reason(exc)
    return status_reason(snapshot, target)


@dataclass(frozen=True, slots=True)
class Delivery:
    """What the post came to: ``accepted`` True (Omnigent took it), False (nothing reached
    it) or None (it did not answer the post: it may have queued it)."""

    accepted: bool | None
    reason: str | None = None


async def deliver(sessions: omni.OmniSessions, target: MessageTarget, text: str) -> Delivery:
    """Post the owner's ``text`` to the run's own session after a fresh status read."""
    reason = await reach(sessions, target)
    if reason is not None:
        return Delivery(False, reason)
    assert target.host_id is not None and target.session_id is not None
    try:
        await sessions.post_message(target.host_id, target.session_id, posted_text(text))
    except omni.OmniCallError as exc:
        if exc.kind == "unreachable":  # a timeout or a 5xx after the post went out
            return Delivery(None, UNSURE)
        return Delivery(False, _call_reason(exc))
    return Delivery(True)


# --- the audit record ---------------------------------------------------------------------

_VIEW_COLUMNS = "message_id, run_id, text, sent_at, state, reason, via, mcp_client"
_AFTER_VIEW = _VIEW_COLUMNS.count(",") + 1  # the first column a query selects after the view's


def message_view(row: Any) -> dict[str, Any]:
    """A ``WorkerMessageView`` from ``_VIEW_COLUMNS``."""
    return {"message_id": str(row[0]), "run_id": str(row[1]), "text": str(row[2]),
            "sent_at": row[3].isoformat(), "state": str(row[4]), "reason": row[5],
            "via": row[6], "mcp_client": row[7]}


async def message_by_key(conn: Any, run_id: str, key: str) -> tuple[str, dict[str, Any]] | None:
    """The message an Idempotency-Key already sent to this run: (its text, its view)."""
    cur = await conn.execute(
        f"SELECT {_VIEW_COLUMNS} FROM codaf.worker_messages"  # noqa: S608 - a constant
        " WHERE run_id = %s AND idempotency_key = %s",
        (run_id, key),
    )
    row = await cur.fetchone()
    return None if row is None else (str(row[2]), message_view(row))


async def record(
    conn: Any, target: MessageTarget, sent_by: str, text: str, key: str | None, *,
    via: Via, mcp_client: str | None = None,
) -> str | None:
    """The audit row, before anything is posted (``accepted`` NULL); its id, or None when this
    Idempotency-Key already has one. ``via``: PartyFact itself or its ``/mcp`` (#346), with the
    MCP client's self-reported name."""
    message_id = uuid.uuid4().hex
    cur = await conn.execute(
        """
        INSERT INTO codaf.worker_messages
          (message_id, run_id, team_id, launched_by, factory_id, sent_by, text, sandbox_id,
           attempt_id, omni_session_id, idempotency_key, via, mcp_client)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (run_id, idempotency_key) DO NOTHING
        RETURNING message_id
        """,
        (message_id, target.run_id, target.team_id, target.launched_by, target.factory_id,
         sent_by, text, target.sandbox_id, target.attempt_id, target.session_id, key, via,
         mcp_client),
    )
    return message_id if await cur.fetchone() is not None else None


async def _event(conn: Any, source: str, kind: str, run: tuple[str, str, str, str],
                 data: dict[str, Any]) -> None:
    await conn.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        """,
        (*run, source, kind, json.dumps(data, ensure_ascii=True)),
    )


async def settle_post(conn: Any, message_id: str, outcome: Delivery) -> dict[str, Any] | None:
    """Record what Omnigent answered, and the ``worker_message`` event; the message's view
    (None when its run was deleted meanwhile). A message the worker already saw arrive (read
    meanwhile) stays delivered."""
    failed = outcome.reason is not None
    async with conn.transaction():
        cur = await conn.execute(
            f"""
            UPDATE codaf.worker_messages
            SET accepted = %s,
                state = CASE WHEN %s AND state = 'sent' THEN 'failed' ELSE state END,
                reason = CASE WHEN %s AND state = 'sent' THEN %s ELSE reason END,
                updated_at = NOW()
            WHERE message_id = %s
            RETURNING {_VIEW_COLUMNS}, team_id, launched_by, factory_id
            """,  # noqa: S608 - a constant
            (outcome.accepted, failed, failed, outcome.reason, message_id),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        view = message_view(row)
        team_id, launched_by, factory_id = (str(v) for v in row[_AFTER_VIEW:])
        await _event(conn, "human", "worker_message", (team_id, launched_by, factory_id,
                                                       view["run_id"]), view)
    return view


def reply_view(run_id: str, data: Any) -> dict[str, Any] | None:
    """A ``WorkerReplyView`` from a ``worker_reply`` event's data (untrusted text)."""
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        return None
    text = clip_reply(data["text"])
    at = data.get("at")
    return {"run_id": run_id, "text": text, "at": at} if text and isinstance(at, str) else None


async def latest(
    conn: Any, run_ids: list[str]
) -> dict[str, tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    """Each run's newest message (``ChatView.latest_message``) and the worker's latest reply."""
    if not run_ids:
        return {}
    cur = await conn.execute(
        f"""
        SELECT DISTINCT ON (run_id) {_VIEW_COLUMNS} FROM codaf.worker_messages
        WHERE run_id = ANY(%s::text[]) ORDER BY run_id, sent_at DESC, message_id
        """,  # noqa: S608 - a constant
        (run_ids,),
    )
    messages = {str(r[1]): message_view(r) for r in await cur.fetchall()}
    cur = await conn.execute(
        """
        SELECT DISTINCT ON (run_id) run_id, data FROM codaf.events
        WHERE run_id = ANY(%s::text[]) AND type = 'worker_reply' AND source = 'worker'
        ORDER BY run_id, event_id DESC
        """,
        (run_ids,),
    )
    replies = {str(r[0]): reply_view(str(r[0]), r[1]) for r in await cur.fetchall()}
    return {r: (messages.get(r), replies.get(r)) for r in run_ids
            if r in messages or replies.get(r)}


# --- the worker's side: Omni's reach, delivered, the latest reply -----------------------------

# The run's worker and session are gone for good: a message still waiting never arrives now
_ENDED = frozenset({STOPPED, CHAT_CLOSED, HEADLESS, UNKNOWN_SESSION})
# The session is still there (the chat opens, or closes, in a moment): its transcript still reads
_READABLE = frozenset({None, FINISHING, CHAT_CLOSING})
# What a status read or a post can say about the worker's reach (the rest say "try again")
_REACH_REASONS = frozenset({
    SIGN_IN, OMNI_UNREACHABLE, WORKER_OFFLINE, SESSION_GONE, BETWEEN_TURNS, UNKNOWN_SESSION,
    WORKER_PROMPTED,
})

# Its column 15 (row[15]): the run has a message still waiting
_WATCH_SQL = _TARGET_SQL + """
    WHERE r.run_id IN (
        SELECT run_id FROM codaf.runs WHERE state IN ('running', 'publishing')
        UNION SELECT run_id FROM codaf.run_chats WHERE state IN ('open', 'closing')
        UNION SELECT run_id FROM codaf.worker_messages WHERE state = 'sent'
    )
"""  # noqa: S608 - constants
_MATCH_SQL = f"""
    SELECT {_VIEW_COLUMNS}, accepted, EXTRACT(EPOCH FROM sent_at)::float8
    FROM codaf.worker_messages
    WHERE run_id = %s AND sent_at > NOW() - %s AND accepted IS NOT FALSE
    ORDER BY sent_at DESC, message_id DESC LIMIT %s
"""  # noqa: S608 - constants
_PENDING_SQL = f"""
    SELECT {_VIEW_COLUMNS}, accepted, EXTRACT(EPOCH FROM sent_at)::float8
    FROM codaf.worker_messages WHERE run_id = %s AND state = 'sent' ORDER BY sent_at
"""  # noqa: S608 - constants
_TRANSITION_SQL = """
    WITH m AS (
        UPDATE codaf.worker_messages w
        SET state = %s, reason = %s, updated_at = NOW(),
            delivered_at = CASE WHEN %s = 'delivered' THEN NOW() ELSE w.delivered_at END
        FROM codaf.leader l
        WHERE w.message_id = %s AND w.state = ANY(%s::text[]) AND w.accepted IS NOT FALSE
          AND l.id = 1 AND l.epoch = %s
        RETURNING w.team_id, w.launched_by, w.factory_id, w.run_id
    )
    INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
    SELECT team_id, launched_by, factory_id, run_id, 'worker', 'worker_message', %s::jsonb
    FROM m
"""


@dataclass(frozen=True, slots=True)
class _Sent:
    view: dict[str, Any]
    accepted: bool | None
    sent_epoch: float

    @property
    def message_id(self) -> str:
        return str(self.view["message_id"])

    @property
    def state(self) -> str:
        return str(self.view["state"])

    @property
    def sent_at(self) -> datetime:
        return datetime.fromisoformat(self.view["sent_at"])


class MessageWatcher:
    """The worker's side of Message the worker (see the module doc). On each tick, one task
    per due run, at most every ``MESSAGE_POLL_SECONDS``: read the session's status in Omni (the
    bubble's ``blocked_reason``), and, while a message waits or its reply may still change,
    read the run's transcript: delivered, the latest reply, a message not picked up in 10
    minutes. A run whose worker is gone fails its waiting messages with the reason. Every write
    is fenced on ``codaf.leader``."""

    def __init__(self, worker: FactoryWorker) -> None:
        self._w = worker
        self._next_poll: dict[str, float] = {}
        self._polls: dict[str, asyncio.Task[None]] = {}
        self._reach: dict[str, tuple[str | None, float]] = {}

    # --- what the routes and views read -----------------------------------------------------

    def blocked_reason(self, run_id: str) -> str | None:
        """Why the worker's last read of this run's session says it cannot take a message."""
        reason, at = self._reach.get(run_id, (None, 0.0))
        fresh = self._w._monotonic() - at < REACH_STALE_SECONDS
        return reason if fresh and self._w.is_leader else None

    def posted(self, run_id: str, outcome: Delivery) -> None:
        """The route posted (or failed to): what it learned is the reach now, and the transcript
        is read on the next tick."""
        reason = outcome.reason if outcome.reason in _REACH_REASONS else None
        self._reach[run_id] = (reason, self._w._monotonic())
        self._next_poll[run_id] = 0.0

    def busy_run_ids(self) -> set[str]:
        return {r for r, t in self._polls.items() if not t.done()}

    async def settle(self) -> None:
        while tasks := [t for t in self._polls.values() if not t.done()]:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self) -> None:
        tasks = [t for t in self._polls.values() if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._polls.clear()
        self._reach.clear()

    # --- the tick ---------------------------------------------------------------------------

    def _dispatcher(self) -> Any | None:
        d = self._w._target_resolver
        return d if hasattr(d, "client") and hasattr(d, "omni_sessions") else None

    async def tick(self) -> None:
        dispatcher = self._dispatcher()
        if dispatcher is None or not await self._w._require_live_lease():
            return
        async with acquire_connection(self._w._conn) as db:
            cur = await db.execute(_WATCH_SQL)
            rows = await cur.fetchall()
        now = self._w._monotonic()
        seen = set()
        for row in rows:
            target, waiting = _target(row), bool(row[15])
            seen.add(target.run_id)
            task = self._polls.get(target.run_id)
            if (task is not None and not task.done()) or now < self._next_poll.get(
                    target.run_id, 0.0):
                continue
            self._next_poll[target.run_id] = now + MESSAGE_POLL_SECONDS
            self._polls[target.run_id] = asyncio.create_task(
                self._guarded(target.run_id, self._poll(dispatcher, target, waiting)),
                name=f"codaf-messages-{target.run_id}",
            )
        busy = self.busy_run_ids()
        for run_id in {*self._reach, *self._next_poll, *self._polls} - seen - busy:
            self._reach.pop(run_id, None)  # a run no longer watched
            self._next_poll.pop(run_id, None)
            self._polls.pop(run_id, None)

    async def _guarded(self, run_id: str, work: Coroutine[Any, Any, None]) -> None:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - one run never stops another
            logger.exception("Messages of run %s: poll failed", run_id)

    async def _poll(self, dispatcher: Any, target: MessageTarget, waiting: bool) -> None:
        state = blocked_reason(target)
        if state in _ENDED:
            self._reach.pop(target.run_id, None)
            if waiting:  # every message still waiting, however old
                for sent in await self._sent(target.run_id, _PENDING_SQL):
                    await self._transition(sent, "failed", STOPPED_BEFORE, ("sent",))
            return
        sessions = dispatcher.omni_sessions
        if state is None and sessions is not None:
            self._reach[target.run_id] = (await reach(sessions, target), self._w._monotonic())
        read = None
        if state in _READABLE:
            sent = await self._sent(target.run_id)
            if self._transcript_due(target, sent):
                read = await self._read(dispatcher.client, target, sent)
            if read is not None:
                await self._apply(target, sent, read)
        if waiting:  # not picked up in time, whether or not the transcript could be read
            late = datetime.now(UTC) - DELIVERY_TIMEOUT
            for sent in await self._sent(target.run_id, _PENDING_SQL):
                if sent.sent_at < late:
                    await self._transition(sent, "failed", NOT_PICKED_UP, ("sent",))

    def _transcript_due(self, target: MessageTarget, sent: list[_Sent]) -> bool:
        if not sent:
            return False
        now = datetime.now(UTC)
        busy = target.working or target.worker_busy is True
        return busy or any(
            s.state == "sent" or (s.state == "failed" and s.sent_at > now - RECHECK_FAILED)
            for s in sent
        ) or sent[-1].sent_at > now - REPLY_WATCH

    async def _sent(self, run_id: str, sql: str = _MATCH_SQL) -> list[_Sent]:
        """The run's newest messages Omnigent took (or may have), oldest first; with
        ``_PENDING_SQL``, every message still waiting."""
        params = (run_id,) if sql is _PENDING_SQL else (run_id, MATCH_WINDOW, MATCH_LIMIT)
        async with acquire_connection(self._w._conn) as db:
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
        out = [_Sent(message_view(r), r[_AFTER_VIEW], float(r[_AFTER_VIEW + 1])) for r in rows]
        return out if sql is _PENDING_SQL else out[::-1]

    async def _read(
        self, client: Any, target: MessageTarget, sent: list[_Sent]
    ) -> TranscriptRead | None:
        """Run ``TRANSCRIPT_PY`` in the run's Sandbox, only while it is running (an exec would
        start a stopped one). None when it cannot be read now."""
        if target.sandbox_id is None or target.repo_dir is None:
            return None
        messages = [(s.message_id, s.sent_epoch, posted_text(s.view["text"])) for s in sent]
        try:
            info = await client.get(target.sandbox_id)
            if info is None or info.state is not SandboxState.RUNNING:
                return None
            res = await client.exec(
                target.sandbox_id, transcript_argv(target.repo_dir, messages),
                timeout_seconds=TRANSCRIPT_EXEC_SECONDS,
            )
        except (CredentialUnavailableError, SandboxClientError) as exc:
            logger.info("Messages of run %s: transcript not read (%s)", target.run_id,
                        type(exc).__name__)
            return None
        return read_transcript_output(res.stdout) if res.exit_code == 0 else None

    async def _apply(self, target: MessageTarget, sent: list[_Sent], read: TranscriptRead) -> None:
        for s in sent:
            if s.message_id in read.delivered and s.state != "delivered":
                await self._transition(s, "delivered", None, ("sent", "failed"))
        if read.reply is not None:
            await self._reply(target, read.reply)

    async def _transition(
        self, sent: _Sent, state: str, reason: str | None, from_states: tuple[str, ...]
    ) -> None:
        if not await self._w._require_live_lease():
            return
        view = {**sent.view, "state": state, "reason": reason}
        async with acquire_connection(self._w._conn) as db:
            await db.execute(_TRANSITION_SQL, (
                state, reason, state, sent.message_id, list(from_states), self._w.epoch,
                json.dumps(view, ensure_ascii=True),
            ))

    async def _reply(self, target: MessageTarget, reply: WorkerReply) -> None:
        """A ``worker_reply`` event when the reply is not the last one recorded."""
        at = (reply.at or datetime.now(UTC)).isoformat()
        if not await self._w._require_live_lease():
            return
        async with acquire_connection(self._w._conn) as db:
            cur = await db.execute(
                """
                SELECT data FROM codaf.events
                WHERE run_id = %s AND type = 'worker_reply' AND source = 'worker'
                ORDER BY event_id DESC LIMIT 1
                """,
                (target.run_id,),
            )
            last = await cur.fetchone()
            data = last[0] if last and isinstance(last[0], dict) else {}
            if data.get("text") == reply.text and (reply.at is None or data.get("at") == at):
                return
            await db.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                SELECT %s, %s, %s, %s, 'worker', 'worker_reply', %s::jsonb
                FROM codaf.leader l WHERE l.id = 1 AND l.epoch = %s
                """,
                (target.team_id, target.launched_by, target.factory_id, target.run_id,
                 json.dumps({"text": reply.text, "at": at, "untrusted": True},
                            ensure_ascii=True), self._w.epoch),
            )
