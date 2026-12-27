"""TDD (#368): a cancelled task stops, even when what it waited for ends at that very moment.

Python 3.11's ``asyncio.wait_for`` drops a cancel that arrives just as the awaited call finishes,
and the task runs on. ``asyncio.timeout`` does not. The first two tests cancel at every step of the
event loop around that moment; the last one keeps new ``asyncio.wait_for`` calls out of the backend.
"""

from __future__ import annotations

import ast
import asyncio
import dataclasses
import json
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from codaf.evidence.tree import HeadTree
from codaf.terminal.ug_wiring import UgTerminalProvisioner, _default_runner
from codaf.validation import repo_source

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
        now.update(_calls(ast.parse(path.read_text())))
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
