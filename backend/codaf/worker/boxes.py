"""The worker's view of shared Sandboxes (#315, "Prefer same Sandbox when available").

A new run joins the owner's reusable Sandbox while it is **available**, each run as its own
worker (its own folder, branch, Omni host and session; ``codaf.execution.sandbox``):

- it is ``ready`` and has its hardening;
- it has fewer than ``SHARED_SANDBOX_CAPACITY`` active runs (busy runs and open chats);
- no other run is preparing it right now (``box_exclusive``: being restarted, hardened again,
  or reset as the first run in it);
- with runs in it, it is running on the boot it was hardened on, with at least
  ``SHARED_MIN_LEFT_SECONDS`` (or the run's own wall clock) before its 24 h cap, its guardrails
  are this PartyFact's (not drifted), and the run is a Claude run (Codex reads one shared skills
  dir);
- empty, a stopped one is started and hardened again by the run, as before (#296), and a
  running one needs the same time left.

Otherwise the run gets a Sandbox of its own, deleted when it ends. It never waits. A drifted
Sandbox with runs in it is hardened again only once it is empty.

Ending a run there kills only that run's processes (``reusable.run_end_argv``); only the last
run's end resets the whole Sandbox (``kill -KILL -1``, Python's user site). A per-Sandbox lock
makes "who else is in it" and that reset one step, and the dispatch decision another, so a run
never joins just as the last one resets it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from codaf.db.pool import acquire_connection
from codaf.execution import reusable
from codaf.interfaces.sandbox import SandboxClient, SandboxState

if TYPE_CHECKING:
    from codaf.worker.loop import FactoryWorker

logger = logging.getLogger(__name__)

Place = Literal["take", "join"]
# A dispatch waits at most this long for a Sandbox's lock (held while a run ends in it, one exec)
LOCK_WAIT_SECONDS = 5.0
END_TIMEOUT_SECONDS = 30


class SharedBoxes:
    """Who is in each shared Sandbox, and the lock that serializes joining and resetting it."""

    def __init__(self, worker: FactoryWorker) -> None:
        self._w = worker
        self._locks: dict[str, asyncio.Lock] = {}
        # Runs the worker is still finishing (publishing, opening the chat, ending) per Sandbox:
        # their state already reads ended, but their worker may still be alive
        self.finishing: dict[str, str] = {}
        # Sandboxes whose guardrails a joining run could not confirm: no run joins one until it
        # is empty and the next run in it has hardened it again
        self.suspect: set[str] = set()

    def lock(self, sandbox_id: str) -> asyncio.Lock:
        return self._locks.setdefault(sandbox_id, asyncio.Lock())

    async def active(self, sandbox_id: str, *, exclude: frozenset[str] = frozenset()) -> set[str]:
        """The runs active in ``sandbox_id``: in Lakebase (busy, or a chat open), being cancelled
        or being finished by this worker."""
        async with acquire_connection(self._w._conn) as db:
            ids = await reusable.active_run_ids(db, sandbox_id)
        return (ids | self._in_memory(sandbox_id)) - exclude

    def _in_memory(self, sandbox_id: str) -> set[str]:
        """Runs this worker is cancelling or finishing there (their state may read ended)."""
        return {r for r, s in [*self._w._cancelling_boxes.items(), *self.finishing.items()]
                if s == sandbox_id}

    def exclusive(self, sandbox_id: str) -> bool:
        """Another run is preparing it on its own (a reset, a restart, a hardening)."""
        return any(
            a.handle.sandbox_id == sandbox_id and getattr(a.target, "box_exclusive", False)
            for a in self._w._active.values()
        )

    async def place(
        self, db: Any, box: reusable.ReusableBox, target: Any, wall_clock_seconds: int
    ) -> Place | None:
        """How a new run goes into ``box`` (the module doc), or None for a Sandbox of its own."""
        if box.status != reusable.STATUS_READY or box.hardening is None:
            return None
        if getattr(target, "use_reusable", None) is None or self.exclusive(box.sandbox_id):
            return None
        client: SandboxClient | None = getattr(target, "client", None)
        others = self._in_memory(box.sandbox_id) | await reusable.active_run_ids(db, box.sandbox_id)
        if len(others) >= reusable.SHARED_SANDBOX_CAPACITY or client is None:
            return None
        try:
            info = await client.get(box.sandbox_id)
        except Exception as exc:  # noqa: BLE001 - not known to be available: one of its own
            logger.info("Shared Sandbox %s unreadable (%s)", box.name, type(exc).__name__)
            return None
        if info is None:
            return "take" if not others else None  # gone: the run retires it (#290)
        need = max(reusable.SHARED_MIN_LEFT_SECONDS, wall_clock_seconds)
        left = reusable.seconds_left(info.updated_at, datetime.now(UTC))
        running = info.state is SandboxState.RUNNING
        if running and left is not None and left < need:
            return None
        if not others:
            return "take"  # empty: stopped, restarted or drifted, the run hardens it again
        if box.sandbox_id in self.suspect:
            return None
        if not running or info.updated_at != box.hardening.platform_updated_at:
            return None  # stopped or restarted since: its runs' workers are gone
        drifted = getattr(target, "box_drifted", None)
        if callable(drifted) and drifted(box):
            return None  # hardened again only once it is empty
        if not getattr(target, "can_join", False):
            return None
        return "join"

    async def end_run(
        self, client: SandboxClient, sandbox_id: str, run_id: str, host_id: str | None
    ) -> None:
        """End ``run_id`` in a running shared Sandbox: only its processes, unless it is the last
        run in it (then the whole reset). Unknown peers count as present."""
        async with self.lock(sandbox_id):
            try:
                others = await self.active(sandbox_id, exclude=frozenset({run_id}))
            except Exception as exc:  # noqa: BLE001 - never end every process blind
                logger.warning("Could not read who else is in %s (%s)", sandbox_id,
                               type(exc).__name__)
                others = {"?"}
            argv = (
                reusable.run_end_argv(run_id, host_id) if others
                else reusable.reused_reset_argv("end")
            )
            await client.exec(sandbox_id, argv, timeout_seconds=END_TIMEOUT_SECONDS)
