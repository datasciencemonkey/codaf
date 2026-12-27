"""TDD (#368): a cancelled task stops, even when what it waited for ends at that very moment.

Python 3.11's ``asyncio.wait_for`` drops a cancel that arrives just as the awaited call finishes,
and the task runs on. ``asyncio.timeout`` does not. Libraries use ``wait_for`` too, so whoever stops
a task cancels it again if it has not ended (``codaf.tasks.stop_tasks``). Tests of a real wait
cancel at every step of the event loop around its end. The last ones keep new ``wait_for`` out.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import dataclasses
import json
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from codaf import tasks
from codaf.db.leader import PostgresLeaderLease
from codaf.evidence.tree import HeadTree
from codaf.protocols import FakeCredentialBroker
from codaf.terminal.ug_wiring import UgTerminalProvisioner, _default_runner
from codaf.validation import repo_source
from codaf.worker.loop import FactoryWorker

BACKEND = Path(__file__).resolve().parents[1] / "backend" / "codaf"
STEPS = range(8)


class _Children:
    """Stands in for ``asyncio.create_subprocess_exec``: each child ends when told to."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, out: bytes = b"") -> None:
        self.started = 0
        self.end = asyncio.Event()
        self._out = out
        monkeypatch.setattr(asyncio, "create_subprocess_exec", self._start)

    async def _start(self, *_: Any, **__: Any) -> _Children:
        self.started += 1
        return self

    pid = 0
    returncode = 0

    async def communicate(self, _input: bytes | None = None) -> tuple[bytes, bytes]:
        await self.end.wait()
        self.end.clear()  # the next child runs until it is told to end too
        return self._out, b""

    def kill(self) -> None: ...

    async def wait(self) -> int:
        return 0


async def _stops(task: asyncio.Task[Any], children: _Children, step: int,
                 stop: Callable[[], Awaitable[Any]]) -> bool:
    """End the first child, then ``stop`` the task ``step`` turns of the event loop later."""
    while not children.started:
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    children.end.set()
    for _ in range(step):
        await asyncio.sleep(0)
    stopping = asyncio.ensure_future(stop())
    await asyncio.wait([stopping], timeout=0.3)
    stopped = task.done()
    task.cancel()
    await asyncio.wait([task, stopping], timeout=1)
    return stopped


async def test_stopping_the_app_as_an_install_command_ends_starts_no_other_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``aclose`` waits for the installs: one that ran on would hold the shutdown for minutes."""
    held = []
    for step in STEPS:
        children = _Children(monkeypatch)
        prov = UgTerminalProvisioner(workspace_host="ws.example.com", home_dir=tmp_path)

        async def installs() -> None:
            for name in ("ug", "claude"):
                await _default_runner(["install", name], {}, 600)

        monkeypatch.setattr(prov, "ensure_ready", installs)
        monkeypatch.setattr(prov, "_pending", lambda: False)
        task = prov.kick()
        assert task is not None
        if not await _stops(task, children, step, prov.aclose):
            held.append(step)
    assert held == []


async def test_a_review_cancelled_as_its_download_ends_does_not_go_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(repo_source, "_kill_group", lambda _pid: None)
    fields = {f.name: [] for f in dataclasses.fields(HeadTree) if f.name != "root"}
    went_on, reading = [], asyncio.Event()
    for step in STEPS:
        children = _Children(monkeypatch, json.dumps(fields).encode())

        async def review() -> None:
            async with repo_source.commit_tree("https://github.com/acme/app", "a" * 40):
                reading.set()
                await asyncio.Event().wait()  # reads the files and asks the model

        task = asyncio.create_task(review())

        async def cancel(it: asyncio.Task[None] = task) -> None:
            it.cancel()
            await asyncio.wait([it])

        if not await _stops(task, children, step, cancel):
            went_on.append(step)
    assert went_on == []

    # Without a cancel, the same review does go on
    children = _Children(monkeypatch, json.dumps(fields).encode())
    children.end.set()
    reading.clear()
    task = asyncio.create_task(review())
    await asyncio.wait_for(reading.wait(), 5)
    task.cancel()
    await asyncio.wait([task])


async def _drops_one_cancel() -> None:
    """Runs on after its first cancel, as a task waiting in a library's ``wait_for`` can."""
    try:
        await asyncio.Event().wait()
    except asyncio.CancelledError:
        await asyncio.Event().wait()


def _worker(pg_dsn: str, conn: Any) -> FactoryWorker:
    return FactoryWorker(conn=conn, lease=PostgresLeaderLease(pg_dsn),
                         broker=FakeCredentialBroker())


async def test_stopping_a_run_deletes_its_sandbox_though_the_pool_drops_the_cancel(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``psycopg_pool`` waits with ``wait_for`` for a free connection. The owner's Stop comes as
    the run's own task gets one there: it must not wait for the run to end by itself."""
    monkeypatch.setattr(tasks, "GRACE_SECONDS", 0.05)
    not_stopped = []
    async with AsyncConnectionPool(pg_dsn, min_size=1, max_size=1, open=False) as pool:
        for step in range(12):
            worker, ended = _worker(pg_dsn, pool), []

            class Target:
                def __init__(self, log: list[str]) -> None:
                    self.log = log

                async def cancel(self, _handle: object) -> None:
                    self.log.append("sandbox deleted")

            async def record(*_: object, **__: object) -> None: ...

            async def run() -> None:
                async with pool.connection():
                    pass
                await asyncio.Event().wait()  # polls the Sandbox until the worker is done

            held = await pool.getconn()
            task = asyncio.create_task(run())
            await asyncio.sleep(0.02)  # queued for the pool's only connection
            worker._active["run-1"] = SimpleNamespace(  # type: ignore[assignment]
                task=task, target=Target(ended), handle=None)
            worker._record_attempt = record  # type: ignore[method-assign, assignment]
            await pool.putconn(held)
            for _ in range(step):
                await asyncio.sleep(0)
            stop = asyncio.create_task(worker.cancel_active_run("run-1"))
            await asyncio.wait([stop], timeout=0.5)
            if not ended:
                not_stopped.append(step)
            task.cancel()
            await asyncio.wait([stop, task], timeout=5)
    assert not_stopped == []


async def test_a_stop_request_that_is_cut_off_still_deletes_the_sandbox(pg_dsn: str) -> None:
    worker, deleted = _worker(pg_dsn, None), []

    class Target:
        async def cancel(self, _handle: object) -> None:
            deleted.append(True)

    async def record(*_: object, **__: object) -> None: ...

    task = asyncio.create_task(_drops_one_cancel())
    worker._active["run-1"] = SimpleNamespace(  # type: ignore[assignment]
        task=task, target=Target(), handle=None)
    worker._record_attempt = record  # type: ignore[method-assign, assignment]
    stop = asyncio.create_task(worker.cancel_active_run("run-1"))
    await asyncio.sleep(0.02)
    stop.cancel()
    await asyncio.wait([stop, task], timeout=1)
    assert deleted == [True] and task.cancelled()


@pytest.mark.parametrize("where", ["runs", "evidence", "boxes", "chats", "chat closes",
                                   "messages"])
async def test_the_worker_gives_its_lease_back_though_a_task_drops_its_cancel(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch, where: str,
) -> None:
    monkeypatch.setattr(tasks, "GRACE_SECONDS", 0.05)
    worker = _worker(pg_dsn, None)
    released = asyncio.Event()

    async def release() -> None:
        released.set()

    async def nothing(*_: object, **__: object) -> None: ...

    monkeypatch.setattr(worker._lease, "release", release)
    monkeypatch.setattr(worker, "_record_attempt", nothing)
    task = asyncio.create_task(_drops_one_cancel())
    await asyncio.sleep(0)
    {
        "runs": lambda: worker._active.update(r=SimpleNamespace(  # type: ignore[call-overload]
            task=task, target=SimpleNamespace(cleanup=nothing), handle=None)),
        "evidence": lambda: worker._evidence_tasks.add(task),
        "boxes": lambda: worker._box_tasks.update(r=task),
        "chats": lambda: worker._chats._polls.update(r=task),
        "chat closes": lambda: worker._chats._closing.update(r=task),
        "messages": lambda: worker._messages._polls.update(r=task),
    }[where]()
    stopping = asyncio.create_task(worker.stop())
    await asyncio.wait([stopping], timeout=2)
    ended = released.is_set() and task.cancelled()
    task.cancel()
    await asyncio.wait([stopping, task], timeout=2)
    assert ended


async def test_stop_tasks_gives_up_on_one_that_never_stops_and_says_so_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(tasks, "GRACE_SECONDS", 0.05)
    let_go = asyncio.Event()

    async def stubborn() -> None:
        while not let_go.is_set():
            with contextlib.suppress(asyncio.CancelledError):
                await let_go.wait()

    task = asyncio.create_task(stubborn(), name="codaf-stubborn")
    await asyncio.sleep(0)
    try:
        await asyncio.wait_for(tasks.stop_tasks([task]), 5)
    finally:
        let_go.set()
    assert [r.getMessage() for r in caplog.records] == [
        "Did not stop after 3 cancels, left behind: codaf-stubborn"]


async def test_stop_tasks_lets_a_task_clean_up_before_it_cancels_again() -> None:
    cleaned = False

    async def tidy() -> None:
        nonlocal cleaned
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.2)
            cleaned = True

    task = asyncio.create_task(tidy())
    await asyncio.sleep(0)
    await tasks.stop_tasks([task])
    assert cleaned


async def test_stop_tasks_cut_short_cancels_what_is_left_again() -> None:
    """The app's own stop limits the worker's: what has not ended yet gets its second cancel."""
    task = asyncio.create_task(_drops_one_cancel())
    await asyncio.sleep(0)
    stopping = asyncio.create_task(tasks.stop_tasks([task]))
    await asyncio.sleep(0.02)
    stopping.cancel()
    await asyncio.wait([stopping, task], timeout=1)
    assert stopping.cancelled() and task.cancelled()


# Today's calls, by the function they are in (so a file can be split or moved). Each was read for
# #368: a cancel dropped there only lets a short call finish. Never raise a number or add a name.
ALLOWED = Counter({
    "_call": 1, "_final": 2, "_gen": 1, "_handle_client": 1, "_read_head": 1,
    "_read_pty": 1, "_run_child": 1, "_run_probe": 1, "_states": 1, "_supervised_worker": 1,
    "aclose": 1, "build_evidence_in_subprocess": 2, "closed": 1, "dispatch_queued_runs": 1,
    "lookup": 1, "reachability": 1, "respond": 1, "run_worker_loop": 2, "serve": 5, "stop": 1,
    "track_pull_requests": 1,
})
# Gone once #409 (the terminal relay) lands; then delete this.
UNTIL_409 = Counter({"_diagnose": 1, "_from_omnigent": 2, "_read_turn": 1, "_watch": 1, "open": 1,
                     "run": 1})


def _calls(tree: ast.AST, inside: str = "<module>") -> Counter[str]:
    """``asyncio.wait_for`` by innermost function, also when it is imported by name."""
    found: Counter[str] = Counter()
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.Attribute) and node.attr == "wait_for" and isinstance(
            node.value, ast.Name
        ) and node.value.id == "asyncio":
            found[inside] += 1
        if isinstance(node, ast.ImportFrom) and node.module == "asyncio":
            found["an import"] += sum(a.name == "wait_for" for a in node.names)
        name = node.name if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else inside
        found.update(_calls(node, name))
    return found


def test_the_backend_gets_no_new_wait_for() -> None:
    now: Counter[str] = Counter()
    for path in BACKEND.rglob("*.py"):
        if "wait_for" in (source := path.read_text()):
            now.update(_calls(ast.parse(source)))
    new = now - ALLOWED - UNTIL_409
    assert not new, (
        f"New asyncio.wait_for in {dict(new)}. It can drop a cancel on Python 3.11: write "
        "`async with asyncio.timeout(seconds):` instead (AGENTS.md section 5, rule 13)."
    )
    gone = ALLOWED - now
    assert not gone, f"Fewer asyncio.wait_for than listed: lower ALLOWED by {dict(gone)}."


def test_the_check_sees_each_way_to_call_it() -> None:
    source = ("from asyncio import wait_for\n"
              "async def a():\n    await asyncio.wait_for(x(), 1)\n"
              "    async def b():\n        await asyncio.wait_for(x(), 1)\n")
    assert _calls(ast.parse(source)) == Counter({"an import": 1, "a": 1, "b": 1})
