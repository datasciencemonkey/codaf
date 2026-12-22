"""Open worker chats (#313): kept after the first publish, pushed to the PR, closed on request.

A run's chat opens when its first task ended cleanly in an Omni session that stays live (the
attempt's ``result.json`` says ``"chat": "open"``, ``SandboxTarget.chat_open``), whether it shipped
a PR or found no changes. The worker records it in ``codaf.run_chats`` and keeps its Sandbox; from
then on ``ChatKeeper`` watches it on every tick, at most every ``CHAT_POLL_SECONDS``:

* **Pushes.** The wrapper writes one update per reply that moved the branch (``chat/update.json``
  after its bundle, ``codaf_wrapper._ChatUpdates``). The newest one not yet handled is downloaded
  as hostile input and handed to ``GitHubPublisher.push_update``: the same bundle check as the
  first publish, then the same head branch and PR (a follow-up PR after a merge). Its summary is
  a ``pr_updated`` event: the worker's ``done`` and ``you`` (untrusted) and the app's ``matters``.
  A push held for a reason that can clear by itself (GitHub disconnected) is tried again; any
  other held, rejected or stopped push is recorded (``push_held_reason``) and the next update
  tries again, except after a PR closed unmerged, which stops pushes for good.
* **Closing** (``state`` ``closing``): the owner's Close, archiving, or deleting or stopping the
  reusable Sandbox asks for it (the routes set ``closing`` and ``close_reason``); the 24 h cap,
  a stopped Sandbox or a worker that died close it by themselves. A close asks the wrapper to
  end (``close.json``: mid-reply, that reply is stopped and adds nothing), waits for it, makes
  the final push of anything new, then deletes the run's own Sandbox or ends the run in the
  reused one, and records ``chat_closed`` with the reason. Only that run's worker is touched.
* **A final push that cannot go yet** (GitHub disconnected, as after every redeploy, or signed
  out) does not hold the close up: the chat closes with ``final_push_pending``, and the worker
  pushes that update from the run folder (in the workspace, not the Sandbox) once it can.
* **Restarts.** Everything is in ``codaf.run_chats``, including what the run published with (repo,
  branch, ticket paths: never re-read from the factory): a new leader picks every open chat up on
  its first tick (open chats are not in flight, so restart recovery never fails them), and a
  close a restart cut off is finished. ``stop()`` leaves open chats running.

Polls and closes run as one background task per chat, so a slow push never holds up the
worker's tick. An update is new when its bundle's sha256 differs from the last one handled (its
``seq`` is agent-written). Every database write is fenced on ``codaf.leader``, and the lease is
checked again before each GitHub push and Sandbox delete. No token is stored or logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from codaf.db.pool import acquire_connection
from codaf.execution import reusable
from codaf.execution.run_results import summarize_run_folder
from codaf.execution.sandbox import (
    HOOK_LOG_MAX_BYTES,
    RESULT_BUNDLE_MAX_BYTES,
    WORK_ROOT,
    SandboxAttemptRecord,
)
from codaf.interfaces.credentials import CredentialUnavailableError
from codaf.interfaces.sandbox import SandboxClientError, SandboxFileTooLargeError, SandboxState
from codaf.interfaces.worker import run_folder_path
from codaf.publisher.github_publisher import (
    RECONNECT_GITHUB_REASON,
    ChatPushState,
    PushOutcome,
)

if TYPE_CHECKING:
    from codaf.worker.loop import FactoryWorker, _ActiveExecution

logger = logging.getLogger(__name__)

CHAT_POLL_SECONDS = 15.0
CLOSE_WAIT_SECONDS = 60.0  # the wrapper's own poll is 3 s; then it stops the session and host
CLOSE_POLL_SECONDS = 2.0
FINAL_READS = 5  # the run folder can show the wrapper's last write a poll late (#217)
SANDBOX_CAP = timedelta(hours=24)  # the platform's per-start cap
CAP_MARGIN = timedelta(minutes=10)  # close before it, while the Sandbox still answers
UPDATE_JSON_MAX_BYTES = 16 * 1024
SMALL_JSON_MAX_BYTES = 1024
SUMMARY_TEXT_MAX_CHARS = 500
_BUNDLE_NAME = re.compile(r"^update-[1-9][0-9]{0,8}\.bundle$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SHA1 = re.compile(r"^[0-9a-f]{40}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Why a chat closed (ChatView.closed_reason), app-written
OWNER_CLOSED = "You closed the chat."
ARCHIVED = "You archived the run, so its chat closed first."
CAP_REACHED = "The Sandbox reached its 24-hour limit, so the chat closed."
SANDBOX_STOPPED = "The Sandbox stopped, so the chat closed."
SANDBOX_DELETED = "You deleted the Sandbox, so its chats closed."
SANDBOX_STOPPED_BY_OWNER = "You stopped the Sandbox, so its chats closed."
WORKER_STOPPED = "The worker stopped, so the chat closed."
SANDBOX_UNCONFIRMED = (  # #315: a run joining its shared Sandbox could not confirm its guardrails
    "PartyFact could no longer confirm the guardrails of its shared Sandbox, so the chat closed."
)
STOPPED_IN_OMNI = "The chat was stopped in Omni, so it closed."
SIGN_IN_EXPIRED = (
    "The sign-in ran out while the chat was open, so it closed. Sign in again to start a new run."
)
# Why the newest changes are not on the PR (ChatView.push_held_reason)
SIGN_IN_TO_KEEP = "Sign in again to keep this chat open"
TOO_LARGE = (
    "This update's bundle is larger than 10 MiB, which the Workspace API cannot serve, so it was"
    " not pushed."
)
# The wrapper's own reasons (chat/closed.json, agent-writable): only ever mapped to these texts
_WRAPPER_REASONS = {
    "omni_session_ended": STOPPED_IN_OMNI,
    "chat_timed_out": CAP_REACHED,
}


@dataclass(slots=True)
class _Chat:
    """One ``codaf.run_chats`` row, with the run's issue number and base."""

    run_id: str
    team_id: str
    launched_by: str
    factory_id: str
    state: str
    sandbox_id: str
    attempt_id: str
    reusable: bool
    worker_pid: str
    worker_branch: str
    closes_at: datetime
    close_reason: str | None
    seq: int
    push: ChatPushState
    follow_up_prs: list[dict[str, Any]]
    pushes_stopped: bool
    blocked_seen: int
    push_held_reason: str | None
    worker_busy: bool | None
    repo: str
    base_branch: str
    title: str
    ticket_paths: list[str]
    allowed_paths: list[str]
    last_sha: str | None
    final_push_pending: bool
    issue_number: int
    base_sha: str
    omni_host_id: str | None = None  # #315: its worker's host, to end only it in a shared one


_CHATS_SQL = """
    SELECT c.run_id, c.team_id, c.launched_by, c.factory_id, c.state, c.sandbox_id, c.attempt_id,
           c.reusable, c.worker_pid, c.worker_branch, c.closes_at, c.close_reason, c.seq,
           c.head_branch, c.pr_number, c.pr_url, c.pushed_head, c.pushed_worker_head,
           c.tree_base_sha, c.tree_base_worker_head, c.follow_up_prs, c.pushes_stopped,
           c.blocked_seen, c.push_held_reason, c.worker_busy, c.repo, c.base_branch, c.title,
           c.ticket_paths, c.allowed_paths, c.last_bundle_sha256, c.final_push_pending,
           r.issue_number, r.base_sha, a.omni_host_id
    FROM codaf.run_chats c
    JOIN codaf.runs r ON r.run_id = c.run_id
    LEFT JOIN codaf.sandbox_attempts a
      ON a.sandbox_id = c.sandbox_id AND a.attempt_id = c.attempt_id
    WHERE c.state IN ('open', 'closing') OR c.final_push_pending
"""


def _chat_from(row: Any) -> _Chat:
    follow = row[20] if isinstance(row[20], list) else []
    return _Chat(
        run_id=str(row[0]), team_id=str(row[1]), launched_by=str(row[2]), factory_id=str(row[3]),
        state=str(row[4]), sandbox_id=str(row[5]), attempt_id=str(row[6]), reusable=bool(row[7]),
        worker_pid=str(row[8]), worker_branch=str(row[9]), closes_at=row[10],
        close_reason=row[11], seq=int(row[12]),
        push=ChatPushState(
            head_branch=str(row[13]), pr_number=row[14], pr_url=row[15], pushed_head=row[16],
            pushed_worker_head=row[17], tree_base_sha=str(row[18]),
            tree_base_worker_head=str(row[19]), follow_ups=len(follow),
        ),
        follow_up_prs=follow, pushes_stopped=bool(row[21]), blocked_seen=int(row[22]),
        push_held_reason=row[23], worker_busy=row[24], repo=str(row[25]),
        base_branch=str(row[26]), title=str(row[27]), ticket_paths=list(row[28]),
        allowed_paths=list(row[29]), last_sha=row[30], final_push_pending=bool(row[31]),
        issue_number=int(row[32]), base_sha=str(row[33]),
        omni_host_id=str(row[34]) if row[34] else None,
    )


@dataclass(frozen=True, slots=True)
class _Update:
    seq: int
    bundle: str
    sha256: str
    done: str | None
    you: str | None


def _text(value: object) -> str | None:
    """Untrusted worker text for the view: a plain string, control characters dropped, capped."""
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL.sub("", value).strip()[:SUMMARY_TEXT_MAX_CHARS]
    return cleaned or None


def worker_summary(raw: object) -> tuple[str | None, str | None]:
    """``(done, you)`` from the worker's ``summary.json`` as the wrapper passed it on."""
    if not isinstance(raw, dict):
        return None, None
    return _text(raw.get("done")), _text(raw.get("you"))


def _parse_update(raw: bytes | None) -> _Update | None:
    """``chat/update.json`` (agent-writable): only a well-formed one is ever acted on."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    seq, bundle, sha = data.get("seq"), data.get("bundle"), data.get("bundle_sha256")
    if (
        not isinstance(seq, int) or isinstance(seq, bool) or not 0 < seq < 10**9
        or not isinstance(bundle, str) or not _BUNDLE_NAME.fullmatch(bundle)
        or not isinstance(sha, str) or not _SHA256.fullmatch(sha)
    ):
        return None
    done, you = worker_summary(data.get("summary"))
    return _Update(seq=seq, bundle=bundle, sha256=sha, done=done, you=you)


def update_view(at: datetime, done: str | None, you: str | None, matters: Any) -> dict[str, Any]:
    """An ``UpdateSummary``, as the ``pr_updated`` event keeps it."""
    return {
        "at": at.isoformat(),
        "done": done,
        "you": you,
        "matters": [{"kind": m.kind, "text": m.text} for m in matters],
    }


def blocked_total(data: dict[str, Any] | None) -> int:
    """The guardrail blocks a run folder's hook logs record (``summarize_run_folder``)."""
    if not data:
        return 0
    return int(data.get("hook_denials_total") or 0) + int(data.get("judge_blocked_total") or 0)


class _Link:
    """The chat's Sandbox and run folder, through the dispatcher's client and reader."""

    def __init__(self, dispatcher: Any, chat: _Chat, boxes: Any = None) -> None:
        self.client = dispatcher.client
        self.reader = dispatcher.run_folder_reader
        self.chat = chat
        self.boxes = boxes
        self.folder = run_folder_path(dispatcher.owner_workspace_user, chat.run_id)

    async def running(self) -> bool | None:
        """True running, False stopped, None gone."""
        info = await self.client.get(self.chat.sandbox_id)
        if info is None:
            return None
        return info.state is SandboxState.RUNNING

    async def alive(self) -> bool:
        res = await self.client.exec(
            self.chat.sandbox_id, ["kill", "-0", self.chat.worker_pid], timeout_seconds=15
        )
        return res.exit_code == 0

    async def read(self, name: str, cap: int) -> bytes | None:
        return await self.reader.read_file(f"{self.folder}/{name}", max_bytes=cap)

    async def read_json(self, name: str) -> dict[str, Any] | None:
        try:
            raw = await self.read(name, SMALL_JSON_MAX_BYTES)
            data = json.loads(raw) if raw else None
        except (ValueError, RecursionError, SandboxClientError):
            return None
        return data if isinstance(data, dict) else None

    async def request_close(self) -> None:
        path = f"{WORK_ROOT}/{self.chat.run_id}/bundle/close.json"
        await self.client.upload(self.chat.sandbox_id, path, b"{}", mode=0o644)

    async def end(self, running: bool | None) -> bool:
        """Delete the run's own Sandbox (True), or end this run in the reused one (False): only
        its processes while other runs are in it (#315)."""
        if not self.chat.reusable:
            await self.client.delete(self.chat.sandbox_id)
            return True
        if running:  # never start a stopped one to end a run that is not in it any more
            chat = self.chat
            if self.boxes is not None:
                await self.boxes.end_run(self.client, chat.sandbox_id, chat.run_id,
                                         chat.omni_host_id)
            else:
                await self.client.exec(
                    chat.sandbox_id, reusable.run_end_argv(chat.run_id, chat.omni_host_id),
                    timeout_seconds=30,
                )
        return False


class ChatKeeper:
    """The worker's open chats (see the module doc)."""

    def __init__(self, worker: FactoryWorker) -> None:
        self._w = worker
        self._next_poll: dict[str, float] = {}
        self._polls: dict[str, asyncio.Task[None]] = {}
        self._closing: dict[str, asyncio.Task[None]] = {}
        self._signed_out: set[str] = set()

    def _busy(self, tasks: dict[str, asyncio.Task[None]], run_id: str) -> bool:
        task = tasks.get(run_id)
        return task is not None and not task.done()

    def _spawn(self, tasks: dict[str, asyncio.Task[None]], run_id: str, name: str,
               work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work, name=f"codaf-chat-{name}-{run_id}")
        task.add_done_callback(lambda _t: self._w.wake())
        tasks[run_id] = task

    # --- helpers --------------------------------------------------------------------------

    def _dispatcher(self) -> Any | None:
        d = self._w._target_resolver
        ok = all(hasattr(d, a) for a in ("client", "run_folder_reader", "owner_workspace_user"))
        return d if ok else None

    async def _fenced(self, sql: str, params: tuple[Any, ...]) -> bool:
        """One fenced statement (it must end ``... l.id = 1 AND l.epoch = %s``)."""
        if not await self._w._require_live_lease():
            return False
        async with acquire_connection(self._w._conn) as db:
            cur = await db.execute(sql, (*params, self._w.epoch))
            return cur.rowcount > 0

    async def _event(self, chat: _Chat, kind: str, data: dict[str, Any]) -> None:
        await self._fenced(
            """
            INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
            SELECT %s, %s, %s, %s, 'worker', %s, %s::jsonb
            FROM codaf.leader l WHERE l.id = 1 AND l.epoch = %s
            """,
            (chat.team_id, chat.launched_by, chat.factory_id, chat.run_id, kind,
             json.dumps(data, ensure_ascii=True)),
        )

    async def _load(self) -> list[_Chat]:
        async with acquire_connection(self._w._conn) as db:
            cur = await db.execute(_CHATS_SQL + " ORDER BY c.opened_at")
            rows = await cur.fetchall()
        chats = []
        for row in rows:
            try:
                chats.append(_chat_from(row))
            except Exception:  # noqa: BLE001 - one unreadable factory never stops the others
                logger.exception("Open chat %s is unreadable", row[0])
        return chats

    # --- the worker's hooks -----------------------------------------------------------------

    def can_open(self, target: Any) -> bool:
        record = getattr(target, "attempt", None)
        return (
            getattr(target, "chat_open", False) is True
            and isinstance(getattr(target, "worker_pid", None), str)
            and isinstance(record, SandboxAttemptRecord)
            and self._dispatcher() is not None
            and getattr(self._w._publisher, "push_update", None) is not None
            # #315: never in a shared Sandbox whose guardrails a joining run found unconfirmed
            and record.sandbox_id not in getattr(getattr(self._w, "_boxes", None), "suspect", ())
        )

    async def open(
        self,
        active: _ActiveExecution,
        *,
        pr_number: int | None,
        pr_url: str | None,
        commit_sha: str | None,
        worker_head: str | None,
        blocked_seen: int,
    ) -> bool:
        """Record the run's chat as open (fenced); False leaves the run to end as today."""
        target: Any = active.target
        record: SandboxAttemptRecord = target.attempt
        pushed = commit_sha if commit_sha and _SHA1.fullmatch(commit_sha) else None
        head = worker_head if pushed and worker_head and _SHA1.fullmatch(worker_head) else None
        closes_at = record.created_at + SANDBOX_CAP - CAP_MARGIN
        opened = await self._fenced(
            """
            INSERT INTO codaf.run_chats
              (run_id, team_id, launched_by, factory_id, state, sandbox_id, attempt_id, reusable,
               worker_pid, worker_branch, repo, base_branch, title, ticket_paths, allowed_paths,
               closes_at, head_branch, pr_number, pr_url, pushed_head, pushed_worker_head,
               tree_base_sha, tree_base_worker_head, last_push_at, blocked_seen)
            SELECT %s, %s, %s, %s, 'open', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                   %s, %s, %s, %s, %s, CASE WHEN %s::text IS NULL THEN NULL ELSE NOW() END, %s
            FROM codaf.leader l WHERE l.id = 1 AND l.epoch = %s
            ON CONFLICT (run_id) DO NOTHING
            """,
            (
                active.run_id, active.team_id, active.launched_by, active.factory_id,
                record.sandbox_id, record.attempt_id, record.reusable, target.worker_pid,
                active.branch, active.repo, active.base_branch, active.title,
                list(active.ticket_paths), list(active.factory_allowed_paths), closes_at,
                active.branch, pr_number if pushed else None, pr_url if pushed else None,
                pushed, head, active.base_sha, active.base_sha, pushed, blocked_seen,
            ),
        )
        return opened

    def busy_run_ids(self) -> set[str]:
        """Chats being closed or pushed: the worker still writes to their runs."""
        return {r for r in {*self._closing, *self._polls}
                if self._busy(self._closing, r) or self._busy(self._polls, r)}

    async def stop(self) -> None:
        """Leave every open chat running; a close in progress is finished by the next leader."""
        tasks = [t for t in (*self._polls.values(), *self._closing.values()) if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._polls.clear()
        self._closing.clear()

    async def tick(self) -> None:
        """Start each chat's due poll, close or pending final push, one task per chat."""
        if self._dispatcher() is None or not await self._w._require_live_lease():
            return
        now = self._w._monotonic()
        for chat in await self._load():
            if self._busy(self._polls, chat.run_id) or self._busy(self._closing, chat.run_id):
                continue
            if chat.state == "closing":
                self._start_close(chat.run_id)
                continue
            if now < self._next_poll.get(chat.run_id, 0.0):
                continue
            self._next_poll[chat.run_id] = now + CHAT_POLL_SECONDS
            work = self._retry_final(chat) if chat.state == "closed" else self._poll(chat)
            self._spawn(self._polls, chat.run_id, "poll", self._guarded(chat.run_id, work))

    async def _guarded(self, run_id: str, work: Coroutine[Any, Any, None]) -> None:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - one chat never stops another
            logger.exception("Open chat %s poll failed", run_id)

    async def settle(self) -> None:
        """Wait until no poll or close is in progress (tests and tools)."""
        while True:
            tasks = [t for t in (*self._polls.values(), *self._closing.values()) if not t.done()]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- polling ------------------------------------------------------------------------------

    async def _poll(self, chat: _Chat) -> None:
        dispatcher = self._dispatcher()
        assert dispatcher is not None
        link = _Link(dispatcher, chat)
        if datetime.now(UTC) >= chat.closes_at:
            await self._begin_close(chat, CAP_REACHED)
            return
        try:
            running = await link.running()
            if not running:
                await self._begin_close(
                    chat, SIGN_IN_EXPIRED if chat.run_id in self._signed_out else SANDBOX_STOPPED
                )
                return
            if not await link.alive():
                await self._begin_close(chat, await self._ended_reason(chat, link))
                return
            status = await link.read_json("chat/status.json")
            busy = status.get("busy") if status else None
            if isinstance(busy, bool) and busy != chat.worker_busy:
                await self._set(chat, "worker_busy = %s", (busy,))
                chat.worker_busy = busy
            if chat.run_id in self._signed_out:
                self._signed_out.discard(chat.run_id)
                if chat.push_held_reason == SIGN_IN_TO_KEEP:
                    await self._set(chat, "push_held_reason = NULL", ())
                    chat.push_held_reason = None
            await self._take_update(chat, link)
        except CredentialUnavailableError:
            # Signed out: the app cannot read the run folder or the Sandbox until sign-in
            self._signed_out.add(chat.run_id)
            if chat.push_held_reason != SIGN_IN_TO_KEEP:
                await self._set(chat, "push_held_reason = %s", (SIGN_IN_TO_KEEP,))
        except SandboxClientError as exc:
            logger.warning("Open chat %s: Sandbox call failed (%s)", chat.run_id,
                           type(exc).__name__)

    async def _ended_reason(self, chat: _Chat, link: _Link) -> str:
        if chat.run_id in self._signed_out:
            return SIGN_IN_EXPIRED
        closed = await link.read_json("chat/closed.json")
        code = closed.get("reason") if closed else None
        return _WRAPPER_REASONS.get(code, WORKER_STOPPED) if isinstance(code, str) else (
            WORKER_STOPPED
        )

    async def _set(self, chat: _Chat, assignments: str, params: tuple[Any, ...]) -> bool:
        return await self._fenced(
            f"""
            UPDATE codaf.run_chats c SET {assignments}, updated_at = NOW()
            FROM codaf.leader l
            WHERE c.run_id = %s AND (c.state IN ('open', 'closing') OR c.final_push_pending)
              AND l.id = 1 AND l.epoch = %s
            """,  # noqa: S608 - assignments are this module's constants
            (*params, chat.run_id),
        )

    async def _take_update(self, chat: _Chat, link: _Link) -> bool:
        """Push the newest update the wrapper left, if it is not the last one handled. True
        when nothing is left to push; False when it waits (GitHub disconnected, lease lost)."""
        if chat.pushes_stopped:
            return True
        update = _parse_update(await link.read("chat/update.json", UPDATE_JSON_MAX_BYTES))
        if update is None or update.sha256 == chat.last_sha:
            return True
        publisher: Any = self._w._publisher
        connected = getattr(publisher, "github_connected", None)
        if connected is not None and not connected():
            if chat.push_held_reason != RECONNECT_GITHUB_REASON:
                await self._set(chat, "push_held_reason = %s", (RECONNECT_GITHUB_REASON,))
                chat.push_held_reason = RECONNECT_GITHUB_REASON
            return False
        try:
            data = await link.read(f"chat/{update.bundle}", RESULT_BUNDLE_MAX_BYTES)
        except SandboxFileTooLargeError:
            await self._record_push(chat, update, PushOutcome("rejected", (TOO_LARGE,)),
                                    chat.blocked_seen)
            return True
        if not data:
            return False  # not readable yet: the run folder can lag a poll
        local = self._local_dir(chat, update.seq)
        try:
            bundle = _write_new(local, "update.bundle", data)
            blocked = await self._blocked(link, local)
            if not await self._w._require_live_lease():
                return False  # a lost lease halts every write, GitHub's too
            outcome: PushOutcome = await publisher.push_update(
                repo=chat.repo, base_branch=chat.base_branch, base_sha=chat.base_sha,
                branch=chat.worker_branch, issue_number=chat.issue_number, run_id=chat.run_id,
                pr_title=chat.title, bundle_path=bundle, expected_bundle_sha256=update.sha256,
                ticket_paths=chat.ticket_paths, factory_allowed_paths=chat.allowed_paths,
                state=chat.push, blocked=max(0, blocked - chat.blocked_seen),
            )
        finally:
            shutil.rmtree(local, ignore_errors=True)
        await self._record_push(chat, update, outcome, blocked)
        return not (outcome.status == "held" and outcome.retry)

    def _local_dir(self, chat: _Chat, seq: int) -> Path:
        root = self._w.runs_root or Path("/tmp/codaf_runs")  # noqa: S108 - as the worker's
        path = root / chat.run_id / "chat" / f"{seq}-{time.time_ns()}"
        path.mkdir(parents=True, mode=0o700)
        return path

    async def _blocked(self, link: _Link, local: Path) -> int:
        files: dict[str, Path | None] = {}
        for name in ("hook_events.jsonl", "approval_requests.jsonl"):
            try:
                raw = await link.read(name, HOOK_LOG_MAX_BYTES)
            except SandboxClientError:
                raw = None
            files[name] = _write_new(local, name, raw) if raw else None
        data = await asyncio.to_thread(
            summarize_run_folder, result={}, hook_events_path=files["hook_events.jsonl"],
            approval_requests_path=files["approval_requests.jsonl"],
        )
        return blocked_total(data)

    async def _record_push(
        self, chat: _Chat, update: _Update, outcome: PushOutcome, blocked: int
    ) -> None:
        if outcome.status in {"pushed", "opened", "follow_up"} and outcome.state is not None:
            st = outcome.state
            follow = list(chat.follow_up_prs)
            if outcome.status == "follow_up":
                follow.append({"number": st.pr_number, "url": st.pr_url})
            await self._set(
                chat,
                "seq = %s, last_bundle_sha256 = %s, head_branch = %s, pr_number = %s,"
                " pr_url = %s, pushed_head = %s, pushed_worker_head = %s, tree_base_sha = %s,"
                " tree_base_worker_head = %s, follow_up_prs = %s::jsonb, last_push_at = NOW(),"
                " push_held_reason = NULL, blocked_seen = %s",
                (update.seq, update.sha256, st.head_branch, st.pr_number, st.pr_url,
                 st.pushed_head, st.pushed_worker_head, st.tree_base_sha,
                 st.tree_base_worker_head, json.dumps(follow), blocked),
            )
            chat.seq, chat.push, chat.follow_up_prs = update.seq, st, follow
            chat.last_sha = update.sha256
            chat.blocked_seen, chat.push_held_reason = blocked, None
            if outcome.status == "opened":
                await self._first_pr(chat, st)
            now = datetime.now(UTC)
            await self._event(chat, "pr_updated", {
                "pr": {"number": st.pr_number, "url": st.pr_url},
                "update": update_view(now, update.done, update.you, outcome.matters),
            })
            return
        advance = not (outcome.status == "held" and outcome.retry)
        reason = "; ".join(outcome.reasons)[:1000] or None
        stopped = outcome.status == "stopped"
        seq = update.seq if advance else chat.seq
        last = update.sha256 if advance else chat.last_sha
        await self._set(
            chat,
            "seq = %s, last_bundle_sha256 = %s, push_held_reason = %s,"
            " pushes_stopped = pushes_stopped OR %s, blocked_seen = %s",
            (seq, last, reason, stopped, blocked if advance else chat.blocked_seen),
        )
        chat.seq, chat.last_sha, chat.push_held_reason = seq, last, reason
        chat.pushes_stopped = chat.pushes_stopped or stopped
        if advance:
            chat.blocked_seen = blocked

    async def _first_pr(self, chat: _Chat, st: ChatPushState) -> None:
        """"No changes" first: the chat's first push opened the run's PR, so the run shipped."""
        await self._fenced(
            """
            UPDATE codaf.runs r
            SET state = 'in_review', pr_number = %s, pr_url = %s, summary = %s,
                ended_at = NOW(), last_event_at = NOW()
            FROM codaf.leader l
            WHERE r.run_id = %s AND r.state = 'needs_human' AND r.pr_url IS NULL
              AND l.id = 1 AND l.epoch = %s
            """,
            (st.pr_number, st.pr_url, f"Opened PR #{st.pr_number}", chat.run_id),
        )

    # --- closing ----------------------------------------------------------------------------

    async def _begin_close(self, chat: _Chat, reason: str) -> None:
        await self._fenced(
            """
            UPDATE codaf.run_chats c
            SET state = 'closing', close_reason = COALESCE(c.close_reason, %s), updated_at = NOW()
            FROM codaf.leader l
            WHERE c.run_id = %s AND c.state = 'open' AND l.id = 1 AND l.epoch = %s
            """,
            (reason, chat.run_id),
        )
        self._start_close(chat.run_id)

    def _start_close(self, run_id: str) -> None:
        if not self._busy(self._closing, run_id):
            self._spawn(self._closing, run_id, "close", self._close(run_id))

    async def _close(self, run_id: str) -> None:
        dispatcher = self._dispatcher()
        chat = next((c for c in await self._load() if c.run_id == run_id), None)
        if chat is None or chat.state != "closing" or dispatcher is None:
            return
        link = _Link(dispatcher, chat, getattr(self._w, "_boxes", None))
        running: bool | None = None
        last_seq: int | None = None
        try:
            running = await link.running()
            if running and await link.alive():
                await link.request_close()
                until = time.monotonic() + CLOSE_WAIT_SECONDS
                while time.monotonic() < until and await link.alive():
                    await asyncio.sleep(CLOSE_POLL_SECONDS)
            closed = await link.read_json("chat/closed.json")
            seq = closed.get("seq") if closed else None
            last_seq = seq if isinstance(seq, int) and not isinstance(seq, bool) else None
        except (CredentialUnavailableError, SandboxClientError) as exc:
            logger.warning("Open chat %s: could not ask the worker to stop (%s)", run_id,
                           type(exc).__name__)
        settled = False
        try:  # the final push of anything new
            settled = await self._final_push(chat, link, last_seq)
        except Exception:  # noqa: BLE001 - it stays pending; the chat still closes
            logger.exception("Open chat %s: final push failed", run_id)
        if not await self._w._require_live_lease():
            return  # the next leader finishes the close
        deleted = False
        try:
            deleted = await link.end(running)
        except Exception as exc:  # noqa: BLE001 - the reaper deletes a run Sandbox later
            logger.warning("Open chat %s: could not end its Sandbox (%s)", run_id,
                           type(exc).__name__)
        await self._fenced(
            """
            UPDATE codaf.sandbox_attempts a
            SET ended_at = COALESCE(a.ended_at, NOW()),
                deleted_at = CASE WHEN %s THEN COALESCE(a.deleted_at, NOW()) ELSE a.deleted_at END,
                updated_at = NOW()
            FROM codaf.leader l
            WHERE a.sandbox_id = %s AND a.attempt_id = %s AND l.id = 1 AND l.epoch = %s
            """,
            (deleted, chat.sandbox_id, chat.attempt_id),
        )
        reason = chat.close_reason or WORKER_STOPPED
        # One statement: the run stream ends once the chat reads closed, so its chat_closed
        # row must already be there
        async with acquire_connection(self._w._conn) as db:
            await db.execute(
                """
                WITH closed AS (
                    UPDATE codaf.run_chats c
                    SET state = 'closed', closed_at = NOW(), close_reason = %s, worker_busy = NULL,
                        final_push_pending = %s, updated_at = NOW()
                    FROM codaf.leader l
                    WHERE c.run_id = %s AND c.state = 'closing' AND l.id = 1 AND l.epoch = %s
                    RETURNING c.team_id, c.launched_by, c.factory_id, c.run_id
                )
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                SELECT team_id, launched_by, factory_id, run_id, 'worker', 'chat_closed',
                       %s::jsonb
                FROM closed
                """,
                (reason, not settled, run_id, self._w.epoch, json.dumps({"reason": reason})),
            )
        self._next_poll.pop(run_id, None)
        self._signed_out.discard(run_id)

    async def _final_push(self, chat: _Chat, link: _Link, last_seq: int | None) -> bool:
        """Push the newest finished reply's update. The wrapper's ``closed.json`` names its last
        update, and the run folder can show it a poll late, so read until it is there."""
        for _ in range(FINAL_READS):
            if last_seq is None:
                break
            update = _parse_update(await link.read("chat/update.json", UPDATE_JSON_MAX_BYTES))
            if update is not None and update.seq >= last_seq:
                break
            await asyncio.sleep(CLOSE_POLL_SECONDS)
        return await self._take_update(chat, link)

    async def _retry_final(self, chat: _Chat) -> None:
        """A closed chat's update that could not be pushed at the close: push it now."""
        dispatcher = self._dispatcher()
        assert dispatcher is not None
        try:
            settled = await self._take_update(chat, _Link(dispatcher, chat))
        except CredentialUnavailableError:
            if chat.push_held_reason != SIGN_IN_TO_KEEP:
                await self._set(chat, "push_held_reason = %s", (SIGN_IN_TO_KEEP,))
            return
        if settled:
            await self._set(chat, "final_push_pending = FALSE", ())


def _write_new(directory: Path, name: str, data: bytes) -> Path:
    path = directory / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return path


async def request_close(conn: Any, run_ids: list[str], reason: str) -> list[str]:
    """Ask the worker to close these runs' open chats (the routes: Close, archive, a reusable
    Sandbox's Delete or Stop). The worker finishes each on its next tick. Returns the ones now
    closing; a chat already closing keeps the reason it was given first."""
    if not run_ids:
        return []
    cur = await conn.execute(
        """
        UPDATE codaf.run_chats
        SET state = 'closing', close_reason = COALESCE(close_reason, %s), updated_at = NOW()
        WHERE run_id = ANY(%s::text[]) AND state = 'open'
        RETURNING run_id
        """,
        (reason, run_ids),
    )
    return [str(r[0]) for r in await cur.fetchall()]


async def open_chat_runs_in(conn: Any, sandbox_id: str) -> list[str]:
    """The runs with an open (or closing) chat in this Sandbox."""
    cur = await conn.execute(
        "SELECT run_id FROM codaf.run_chats WHERE sandbox_id = %s AND state IN ('open', 'closing')"
        " ORDER BY opened_at",
        (sandbox_id,),
    )
    return [str(r[0]) for r in await cur.fetchall()]

