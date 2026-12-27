"""#394: what each app starts and stops, and in which order.

Recorded on the code before the startup was split into parts, then kept: a part may not start
something earlier, stop it later or leave it running.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool
from tests.test_server_dual_listener import _free_tcp_port

import codaf.runtime as runtime
import codaf.server as server
from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.auth.install_owner import InstallOwnerBinding
from codaf.config import load_settings
from codaf.developer.runtime import DeveloperRuntime
from codaf.execution.sandbox_sdk import SdkSandboxClient
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import ComponentRegistry
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.part import CoreServices, Part, PartRuntime
from codaf.terminal.bearer_sidecar import TerminalBearerSidecar
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.metadata_service import TerminalMetadataService
from codaf.terminal.ug_wiring import UgTerminalProvisioner
from codaf.validation.part import ValidationAgent
from codaf.worker.loop import FactoryWorker

CORE_START = ["database opens", "key", "migrations", "owner"]
DEVELOPER_START = [
    *CORE_START,
    "slot broker",
    "GitHub vault",
    "ticket drafter",
    "slot sandbox_client",
    "slot prepare_worker",
    "slot target_resolver",
    "slot publisher",
    "worker built",
    "slot main_agent",
    "Omnigent supervisor built",
    "terminal sidecar starts",
    "terminal metadata starts",
    "terminal provisioner built",
    "terminal manager built",
    "Path A socket bound",
    "main listener serves",
    "Path A serves",
    "worker takes the lease",
]
DEVELOPER_STOP = [
    "Omnigent supervisor stops",  # with the worker loop
    "worker stops",
    "Omnigent supervisor stops",  # again, in case the loop never ran
    "main agent closes",
    "terminal provisioner closes",
    "terminal metadata closes",
    "terminal sidecar closes",
    "Sandbox client closes",
    "ticket drafter closes",
    "database closes",
]
# Before the split it also built the developer app's ticket drafter, and never used it
VALIDATION_START = [*CORE_START, "slot main_agent", "main listener serves"]
VALIDATION_STOP = ["main agent closes", "database closes"]


# What must close once its step was reached. A terminal service closes even if its own start fails.
CLOSES = {
    "database opens": "database closes",
    "ticket drafter": "ticket drafter closes",
    "slot sandbox_client": "Sandbox client closes",
    "slot main_agent": "main agent closes",
    "terminal sidecar starts": "terminal sidecar closes",
    "terminal metadata starts": "terminal metadata closes",
    "terminal provisioner built": "terminal provisioner closes",
}


class Log(list[str]):
    """The steps, and the one that fails (none unless a test sets it)."""

    fails_at: str | None = None

    def step(self, words: str) -> None:
        self.append(words)
        if words == self.fails_at:
            raise OSError(f"failed on purpose: {words}")


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> Log:
    """The steps as they happen. The real code runs, except what would leave this machine."""
    seen = Log()

    def record(owner: Any, name: str, words: str, *, instead: Any = None) -> None:
        real = instead or getattr(owner, name)

        @functools.wraps(real)
        def call(*args: Any, **kwargs: Any) -> Any:
            seen.step(words.format(*args[1:]))
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, call)

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def sidecar(*_args: Any, **_kwargs: Any) -> Path:
        return Path("/nowhere/bearer.sock")

    async def metadata(*_args: Any, **_kwargs: Any) -> str:
        return "http://127.0.0.1:1"

    record(AsyncConnectionPool, "open", "database opens")
    record(AsyncConnectionPool, "close", "database closes")
    record(runtime, "resolve_cred_key", "key")
    record(runtime, "run_migrations", "migrations")
    boot = InstallOwnerBinding.boot

    async def _boot(*args: Any, **kwargs: Any) -> Any:
        seen.step("owner")
        return await boot(*args, **kwargs)

    monkeypatch.setattr(InstallOwnerBinding, "boot", _boot)
    record(ComponentRegistry, "build", "slot {0}")
    record(GitHubTokenVault, "__init__", "GitHub vault")
    record(TicketDrafter, "__init__", "ticket drafter")
    record(TicketDrafter, "aclose", "ticket drafter closes")
    record(FactoryWorker, "__init__", "worker built")
    record(FactoryWorker, "start_leader", "worker takes the lease")
    record(FactoryWorker, "stop", "worker stops")
    record(OmnigentHostSupervisor, "__init__", "Omnigent supervisor built")
    monkeypatch.setattr(OmnigentHostSupervisor, "check_and_supervise_once", nothing)
    record(OmnigentHostSupervisor, "stop", "Omnigent supervisor stops")
    record(TerminalBearerSidecar, "start", "terminal sidecar starts", instead=sidecar)
    record(TerminalBearerSidecar, "aclose", "terminal sidecar closes")
    record(TerminalMetadataService, "start", "terminal metadata starts", instead=metadata)
    record(TerminalMetadataService, "aclose", "terminal metadata closes")
    record(UgTerminalProvisioner, "__init__", "terminal provisioner built")
    record(UgTerminalProvisioner, "aclose", "terminal provisioner closes")
    record(PtySessionManager, "__init__", "terminal manager built")
    record(SdkSandboxClient, "aclose", "Sandbox client closes")
    record(AgentBricksMainAgent, "aclose", "main agent closes")
    record(server, "bind_path_a_socket", "Path A socket bound")

    real_serve = server._NoSignalUvicornServer.serve

    async def serve(self: Any, sockets: Any = None) -> None:
        seen.step("Path A serves" if sockets else "main listener serves")
        await real_serve(self, sockets=sockets)

    monkeypatch.setattr(server._NoSignalUvicornServer, "serve", serve)
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    assert inspect.iscoroutinefunction(real_serve)
    return seen


def _settings(tmp_path: Path, *, developer: bool) -> Any:
    flag = "true" if developer else "false"
    return load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_BUILD_VARIANT": "dev",
            "CODAF_DEVELOPER_MODE": flag,
            "CODAF_ENABLE_TERMINAL": flag,
            "CODAF_ENABLE_OMNIGENT_HOST": flag,
            "CODAF_OWNER_USER": "owner-394",
            "CODAF_PORT": str(_free_tcp_port()),
            "CODAF_PATH_A_SOCKET": str(tmp_path / "s" / "a.sock"),
        }
    )


@pytest.mark.parametrize(
    ("developer", "start", "stop"),
    [(True, DEVELOPER_START, DEVELOPER_STOP), (False, VALIDATION_START, VALIDATION_STOP)],
    ids=["developer", "validation"],
)
async def test_each_app_starts_and_stops_in_the_same_order_as_ever(
    pg_dsn: str, tmp_path: Path, log: Log, developer: bool, start: list[str], stop: list[str]
) -> None:
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    box: list[Any] = []
    task = asyncio.create_task(
        server.serve_app(_settings(tmp_path, developer=developer), pg_dsn, on_server=box.append)
    )
    try:
        async with asyncio.timeout(60):
            while not (box and box[0].ready.is_set() and len(log) >= len(start)):
                await asyncio.sleep(0.02)
                if task.done():
                    task.result()
        assert log == start
        log.clear()
    finally:
        if box:
            box[0].request_shutdown()
        async with asyncio.timeout(10):  # the platform's budget
            await task
    assert log == stop


@pytest.mark.parametrize("step", DEVELOPER_START[1:-1])
async def test_a_boot_that_fails_closes_exactly_what_it_had_opened(
    pg_dsn: str, tmp_path: Path, log: Log, step: str
) -> None:
    log.fails_at = step
    with pytest.raises(OSError, match="on purpose"):
        async with asyncio.timeout(30):
            await server.serve_app(_settings(tmp_path, developer=True), pg_dsn)
    at = DEVELOPER_START.index(step)
    assert log[: at + 1] == DEVELOPER_START[: at + 1]
    assert not (tmp_path / "s" / "a.sock").exists()
    if step in ("main listener serves", "Path A serves"):  # everything was up by then
        assert [s for s in log if s in DEVELOPER_STOP] == DEVELOPER_STOP
        return
    opened = {CLOSES[s] for s in DEVELOPER_START[:at] if s in CLOSES}
    if step.startswith("terminal") and step.endswith("starts"):
        opened.add(CLOSES[step])
    assert log[at + 1 :] == [s for s in DEVELOPER_STOP if s in opened]


async def test_a_part_starts_and_stops_its_own_work_beside_the_web_server(
    pg_dsn: str, tmp_path: Path, log: Log, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The validation part's place, for its runner."""

    class Runner(PartRuntime):
        task_name = "codaf-validation"

        def __init__(self, core: CoreServices) -> None:
            self.core = core

        def build(self) -> None:
            assert self.core.context.pool is not None and self.core.context.broker is not None
            log.append("part builds")

        async def start(self) -> None:
            log.append("part starts")

        def attach(self, main_app: Any, path_a_app: Any | None) -> None:
            assert path_a_app is None
            main_app.state.runner = self
            log.append("part attaches")

        async def run(self, stop: asyncio.Event) -> None:
            log.append("part runs")
            await stop.wait()
            async with self.core.context.pool.connection() as conn:  # still open while it ends
                await conn.execute("SELECT 1")
            log.append("part ends")

        async def stop(self) -> None:
            log.append("part stops")

    part = Part(name="validation", agent=lambda _ctx: ValidationAgent(), runtime=Runner)
    monkeypatch.setattr("codaf.validation.part.PART", part)
    box: list[Any] = []
    task = asyncio.create_task(
        server.serve_app(_settings(tmp_path, developer=False), pg_dsn, on_server=box.append)
    )
    async with asyncio.timeout(30):
        while not (box and box[0].ready.is_set()):
            await asyncio.sleep(0.02)
            if task.done():
                task.result()
        assert "codaf-validation" in {t.get_name() for t in asyncio.all_tasks()}
        assert isinstance(box[0].main_app.state.runner, Runner)
        box[0].request_shutdown()
        await task
    assert log == [
        *CORE_START, "part builds", "slot main_agent", "part starts", "part attaches",
        "main listener serves", "part runs", "part ends", "main agent closes", "part stops",
        "database closes",
    ]


@pytest.mark.parametrize(("ending", "code"), [("pass", 0), ("raise OSError('no port')", 1)])
def test_the_process_ends_even_if_work_is_left_that_will_not(ending: str, code: int) -> None:
    """A thread and a task that ignore every cancel, as a stuck file check or handler would."""
    script = f"""
import asyncio, sys, time
import codaf.server as server

async def stubborn():
    while True:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            pass

async def serve_app(*args, **kwargs):
    asyncio.get_running_loop().run_in_executor(None, time.sleep, 60)
    serve_app.task = asyncio.create_task(stubborn())
    await asyncio.sleep(0.1)
    {ending}

server.serve_app, server.EXIT_SECONDS = serve_app, 0.5
server.main()
"""
    done = subprocess.run(  # noqa: S603 - this test's own code
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=40,
        cwd=Path(server.__file__).parents[1], env={**os.environ, "CODAF_DEV_MODE": "true"},
    )
    assert done.returncode == code, done.stderr
    assert "leaving now" in done.stderr and ("no port" in done.stderr) == (code == 1)


async def test_a_worker_crash_marks_the_worker_degraded_and_reaches_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def crash(*_args: Any, **_kwargs: Any) -> None:
        raise LookupError("boom")

    monkeypatch.setattr(DeveloperRuntime, "run_worker_loop", crash)
    core = CoreServices(context=None, components=None, lease_dsn=None, bearer=None)  # type: ignore[arg-type]
    developer = DeveloperRuntime(core)
    developer.worker = SimpleNamespace(degraded_reason=None)  # type: ignore[assignment]
    with pytest.raises(LookupError):  # the server logs it, waits and calls run() again
        await developer.run(asyncio.Event())
    assert developer.worker.degraded_reason == "worker_crash:LookupError"
