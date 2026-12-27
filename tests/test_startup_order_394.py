"""#394: what each app starts and stops, and in which order.

Recorded on the code before the startup was split into parts, then kept: a part may not start
something earlier, stop it later or leave it running.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
from pathlib import Path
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
from codaf.execution.sandbox_sdk import SdkSandboxClient
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import ComponentRegistry
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.terminal.bearer_sidecar import TerminalBearerSidecar
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.metadata_service import TerminalMetadataService
from codaf.terminal.ug_wiring import UgTerminalProvisioner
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


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The steps as they happen. The real code runs, except what would leave this machine."""
    seen: list[str] = []

    def record(owner: Any, name: str, words: str, *, instead: Any = None) -> None:
        real = instead or getattr(owner, name)

        @functools.wraps(real)
        def call(*args: Any, **kwargs: Any) -> Any:
            seen.append(words.format(*args[1:]))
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
        seen.append("owner")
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
        seen.append("Path A serves" if sockets else "main listener serves")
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
    pg_dsn: str, tmp_path: Path, log: list[str], developer: bool, start: list[str], stop: list[str]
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
