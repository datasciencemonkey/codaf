"""TDD (#351): the app side of the direct terminal, ``SandboxBridgeBackend``.

It opens ``pf-term-bridge`` over SDK PTY exec on the browser's OBO token and gives the relay what
#348's ``TerminalRelay`` reads from Omnigent's attach. The SDK is faked at ``w.sandbox``; its
``execute_command`` runs the real bridge locally under a PTY against real tmux
(``test_term_bridge_351.Box``), and, like the SDK, its ``close()`` leaves the command running.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from databricks.sdk.errors import NotFound
from databricks.sdk.service import sandbox as sdk

from codaf.execution.worker_bootstrap import files
from codaf.terminal.backends import TerminalRefusedError, TerminalTarget
from codaf.terminal.sandbox_bridge import (
    LAUNCH_SH,
    OboTokenCredential,
    SandboxBridgeBackend,
)
from test_term_bridge_351 import BRIDGE_SRC, RUN, RUNNER, SESSION, Box

HOST = "https://ws-351.cloud.databricks.com"
TOKEN = "obo-351-short-lived"  # noqa: S105 - a stand-in, never a real token
SANDBOX = "pf-run-a-0123456789"

pytestmark = pytest.mark.skipif(not shutil.which("tmux") and not os.environ.get("CI"),
                                reason="needs tmux")


class _LocalPty:
    """``CommandProcess`` over a local PTY child. ``close()`` is client side only."""

    def __init__(self, argv: list[str], cols: int, rows: int) -> None:
        import fcntl
        import struct
        import termios

        self.master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave,  # noqa: S603
                                     start_new_session=True)
        os.close(slave)
        self.closed = threading.Event()
        self.stdout = self
        self.stdin = self
        self.command_id = "cmd-1"
        self.pid = self.proc.pid

    def read1(self, size: int = -1, *, timeout: float | None = None) -> bytes:
        while not self.closed.is_set():
            if select.select([self.master], [], [], 0.05)[0]:
                try:
                    return os.read(self.master, size if size > 0 else 65536)
                except OSError:
                    return b""
        return b""

    def write(self, data: bytes) -> None:
        if self.closed.is_set():
            raise ValueError("stdin is closed")
        os.write(self.master, data)

    def wait(self, timeout: float | None = None) -> int:
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("still running") from exc

    def close(self) -> None:
        self.closed.set()

    def kill(self) -> None:
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        os.close(self.master)


class _FakeSandboxApi:
    """``w.sandbox``: one RUNNING Sandbox; ``execute_command`` runs the bridge locally."""

    def __init__(self, box: Box, **bridge_config: Any) -> None:
        self.box = box
        self.config = bridge_config
        self.calls: list[dict[str, Any]] = []
        self.tokens: list[str] = []
        self.processes: list[_LocalPty] = []
        self.error: Exception | None = None

    def factory(self, token: str) -> _FakeSandboxApi:
        self.tokens.append(token)
        return self

    def get_sandbox(self, name: str) -> sdk.Sandbox:
        if self.error is not None:
            raise self.error
        if name != f"sandboxes/{SANDBOX}":
            raise NotFound(f"{name} not found")
        return sdk.Sandbox(name=name, display_name="pf-run-a",
                           status=sdk.SandboxStatus(state=sdk.SandboxState.SANDBOX_STATE_RUNNING))

    def execute_command(self, name: str, cmd: str, **kw: Any) -> _LocalPty:
        self.calls.append({"name": name, "cmd": cmd, **kw})
        args = kw["args"]
        # The launcher's checks need a root-owned bridge (live gate); here the same bridge
        # source runs on this box's paths with the mode and ids the app sent
        assert args[:2] == ["-c", LAUNCH_SH] and args[3] == hashlib.sha256(
            files.term_bridge_source()).hexdigest() and args[4] == files.TERM_BRIDGE_PATH
        import json

        argv = [sys.executable, "-I", "-c", RUNNER, str(BRIDGE_SRC),
                json.dumps(self.box.config(**self.config)), *args[5:]]
        self.processes.append(_LocalPty(argv, *kw["pty"]))
        return self.processes[-1]


@pytest.fixture
def box() -> Iterator[Box]:
    made = Box()
    yield made
    made.close()


@pytest.fixture
def api(box: Box) -> Iterator[_FakeSandboxApi]:
    fake = _FakeSandboxApi(box)
    yield fake
    for process in fake.processes:
        process.kill()


def _target(**overrides: Any) -> TerminalTarget:
    base: dict[str, Any] = {"run_id": RUN, "sandbox_id": SANDBOX, "host_id": "a" * 32,
                            "session_id": SESSION, "holds_other_runs": False}
    base.update(overrides)
    return TerminalTarget(**base)


def _backend(api: _FakeSandboxApi, *, expires_in: float = 3600, **kw: Any) -> SandboxBridgeBackend:
    import time

    credential = OboTokenCredential(TOKEN, expires_at=time.time() + expires_in)
    return SandboxBridgeBackend(HOST, credential, api_factory=api.factory, **kw)


async def _read_until(stream: Any, needle: bytes, timeout: float = 5.0) -> bytes:
    seen = b""

    async def read() -> None:
        nonlocal seen
        async for chunk in stream:
            assert isinstance(chunk, bytes)
            seen += chunk
            if needle in seen:
                return

    await asyncio.wait_for(read(), timeout)
    return seen


async def test_view_runs_the_bridge_over_pty_exec_with_ids_only_and_relays_the_pane(
    box: Box, api: _FakeSandboxApi,
) -> None:
    sock = box.omni_terminal()
    stream = await _backend(api).open(_target(), "view")
    assert (stream.mode, stream.cols, stream.rows) == ("view", 100, 30)  # the pane's
    assert b"SEED-LINE" in await _read_until(stream, b"SEED-LINE")
    [call] = api.calls
    assert call["name"] == f"sandboxes/{SANDBOX}" and call["cmd"] == "/bin/sh"
    assert call["args"][5:] == ["view", RUN, SESSION]  # ids only: no token, no command
    assert "envs" not in call and call["text"] is False and tuple(call["pty"]) == (80, 24)
    assert set(api.tokens) == {TOKEN} and TOKEN not in repr(call)
    await stream.close()
    assert api.processes[0].wait(5) == 0  # "bye": the bridge detached and exited
    assert stream.close_code == 1000 and box.clients(sock) == []


async def test_control_sends_the_owners_bytes_to_the_pane_and_view_refuses_them(
    box: Box, api: _FakeSandboxApi,
) -> None:
    sock = box.omni_terminal()
    backend = _backend(api)
    viewer = await backend.open(_target(), "view")
    with pytest.raises(TerminalRefusedError) as refused:
        await viewer.send_input(b"VIEW-TYPED")
    assert refused.value.kind == "view_only"
    await viewer.close()
    control = await backend.open(_target(), "control")
    await control.send_input(b"OWNER-TYPED")
    box.until(lambda: "OWNER-TYPED" in box.screen(sock))
    assert "VIEW-TYPED" not in box.screen(sock)
    await control.close()


async def test_control_is_refused_before_any_exec_while_the_sandbox_holds_other_runs(
    box: Box, api: _FakeSandboxApi,
) -> None:
    box.omni_terminal()
    with pytest.raises(TerminalRefusedError) as refused:
        await _backend(api).open(_target(holds_other_runs=True), "control")
    assert refused.value.kind == "view_only" and "other runs" in refused.value.reason.lower()
    assert api.calls == []


def _no_pane(box: Box, api: _FakeSandboxApi) -> dict[str, Any]:
    box.omni_terminal(session_id="999")
    return {}


def _expired(box: Box, api: _FakeSandboxApi) -> dict[str, Any]:
    return {"expires_in": -1}


def _deleted(box: Box, api: _FakeSandboxApi) -> dict[str, Any]:
    api.error = NotFound("sandboxes/pf-run-a-0123456789 not found")
    return {}


def _sdk_down(box: Box, api: _FakeSandboxApi) -> dict[str, Any]:
    api.error = RuntimeError(f"connect failed with Authorization: Bearer {TOKEN}")
    return {}


@pytest.mark.parametrize(("setup", "kind"), [
    (_no_pane, "exited"), (_expired, "signed_out"), (_deleted, "gone"),
    (_sdk_down, "unreachable"),
])
async def test_refusals_and_failures_name_the_relays_close_kind(
    box: Box, api: _FakeSandboxApi, setup: Any, kind: str,
) -> None:
    extra = setup(box, api)
    with pytest.raises(TerminalRefusedError) as refused:
        await _backend(api, **extra).open(_target(), "view")
    assert refused.value.kind == kind and refused.value.reason
    assert TOKEN not in str(refused.value) and TOKEN not in refused.value.reason


async def test_pings_keep_the_bridge_past_its_dead_man_timeout(
    box: Box, api: _FakeSandboxApi,
) -> None:
    sock = box.omni_terminal()
    api.config["ping_timeout"] = 0.6
    stream = await _backend(api, ping_seconds=0.15).open(_target(), "view")
    await asyncio.sleep(1.5)
    assert api.processes[0].proc.poll() is None
    box.tmux(sock, "send-keys", "-t", "main", "-l", "STILL-LIVE")
    assert b"STILL-LIVE" in await _read_until(stream, b"STILL-LIVE")
    await stream.close()


async def test_the_pane_ending_ends_the_stream_with_omnigents_exited_code(
    box: Box, api: _FakeSandboxApi,
) -> None:
    sock = box.omni_terminal(cmd="printf 'SEED-LINE\\n'; read -r _; exit 0")
    stream = await _backend(api).open(_target(), "view")
    await _read_until(stream, b"SEED-LINE")
    box.tmux(sock, "send-keys", "-t", "main", "Enter")

    async def drain() -> None:
        async for _ in stream:
            pass

    await asyncio.wait_for(drain(), 5)
    assert stream.close_code == 4404  # what #348's relay reads as "Claude exited"
    await stream.close()


@pytest.mark.parametrize("make", ["missing", "not_root"])
def test_the_launcher_refuses_a_bridge_that_is_not_partyfacts(tmp_path: Path, make: str) -> None:
    bridge = tmp_path / "pf-term-bridge"
    if make == "not_root":
        bridge.write_bytes(files.term_bridge_source())  # the right bytes, owned by this user
    digest = hashlib.sha256(files.term_bridge_source()).hexdigest()
    res = subprocess.run(["/bin/sh", "-c", LAUNCH_SH, "pf-term-bridge", digest, str(bridge),  # noqa: S603
                          "view", RUN, SESSION], capture_output=True, text=True, timeout=10)
    assert res.returncode == 3
    assert res.stdout == 'evt {"event": "refused", "kind": "outdated"}\n'


async def test_a_stalled_stream_refuses_input_and_closes_without_hanging() -> None:
    from codaf.terminal.sandbox_bridge import BridgeStream

    class _Stalled:
        """The SDK handle of a stream that stopped taking input: every write blocks."""

        def __init__(self) -> None:
            self.stdout = self
            self.stdin = self
            self.gate = threading.Event()

        def read1(self, size: int = -1) -> bytes:
            self.gate.wait()
            return b""

        def write(self, data: bytes) -> None:
            self.gate.wait()

        def wait(self, timeout: float | None = None) -> int:
            raise TimeoutError("still running")

        def close(self) -> None:
            self.gate.set()

    stream = BridgeStream(_Stalled(), "control", ping_seconds=60)
    with pytest.raises(TerminalRefusedError) as refused:
        for _ in range(100):
            await stream.send_input(b"k")
    assert refused.value.kind == "unreachable"
    await asyncio.wait_for(stream.close(), 10)
