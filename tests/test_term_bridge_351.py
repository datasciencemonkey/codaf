"""TDD (#351): ``pf-term-bridge``, the direct terminal on a run's Claude pane, with real tmux.

Each test stands up an Omnigent-shaped tmux server (``omnigent-terminal-*/tmux.sock``, session
``main``, the conversation link option, the pane in the run's repo with ``PF_RUN_ID``) and runs
the real bridge source under a PTY whose size differs from the pane's, the way the app runs it
over SDK PTY exec. The live gates on the Sandbox's tmux 3.4 are in
``project-knowhow/open-terminal-bridge-351.md``.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from collections.abc import Callable, Iterator
from fcntl import ioctl
from pathlib import Path
from typing import Any

import pytest

BRIDGE_SRC = (
    Path(__file__).resolve().parents[1] / "backend" / "codaf" / "execution" / "worker_bootstrap"
    / "bin" / "pf_term_bridge.py"
)
TMUX = shutil.which("tmux") or "/usr/bin/tmux"
RUN, SESSION = "run-a", "2191518998662206"
# Loads the installed script by path, as `python3 -I` runs it, with this box's paths
RUNNER = (
    "import json, sys, importlib.util as u\n"
    "spec = u.spec_from_file_location('pf_term_bridge', sys.argv[1])\n"
    "m = u.module_from_spec(spec); sys.modules['pf_term_bridge'] = m\n"
    "spec.loader.exec_module(m)\n"
    "sys.exit(m.main(sys.argv[3:], m.Config(**json.loads(sys.argv[2]))))\n"
)

# CI installs tmux, so there a missing one fails instead of skipping
pytestmark = pytest.mark.skipif(not shutil.which("tmux") and not os.environ.get("CI"),
                                reason="needs tmux")


class Box:
    """A fake Sandbox: a short root under /tmp (tmux sockets have a ~100-byte path limit)."""

    def __init__(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="pf351-", dir="/tmp"))  # noqa: S108
        self.work = self.root / "partyfact"
        self.sockets: list[Path] = []
        self.sleepers: list[subprocess.Popen[bytes]] = []

    def repo(self, run_id: str) -> Path:
        path = self.work / run_id / "repo"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def omni_terminal(self, run_id: str = RUN, session_id: str = SESSION, *,
                      cmd: str = "printf 'SEED-LINE\\n'; exec cat") -> Path:
        """An Omnigent runner terminal: its own server, session ``main``. The pane is 100x30:
        neither the PTY's 200x60 nor the 80x24 tmux gives a control client by default, so a
        client that counted for the size would show."""
        sock = self.root / f"omnigent-terminal-{len(self.sockets):08d}" / "tmux.sock"
        sock.parent.mkdir(mode=0o700)
        self.tmux(sock, "-f", "/dev/null", "new-session", "-d", "-s", "main", "-x", "100",
                  "-y", "30", "-c", str(self.repo(run_id)), "-e", f"PF_RUN_ID={run_id}",
                  "sh", "-c", cmd)
        self.sockets.append(sock)
        for option in (("window-size", "latest"), ("default-size", "100x30"),
                       ("@omnigent-conversation-link",
                        f"https://ws.example.com/omnigent/c/{session_id}?o=7")):
            self.tmux(sock, "set-option", "-g", *option)
        self.until(lambda: "SEED-LINE" in self.screen(sock) or "SEED" not in cmd)
        return sock

    def tmux(self, sock: Path, *args: str) -> str:
        return subprocess.run([TMUX, "-S", str(sock), *args], check=True, capture_output=True,  # noqa: S603 - fixed test argv
                              text=True, timeout=10).stdout

    def screen(self, sock: Path) -> str:
        return self.tmux(sock, "capture-pane", "-p", "-t", "main")

    def size(self, sock: Path) -> str:
        return self.tmux(sock, "display-message", "-p", "-t", "main",
                         "#{window_width}x#{window_height}").strip()

    def clients(self, sock: Path) -> list[str]:
        out = subprocess.run([TMUX, "-S", str(sock), "list-clients", "-F", "#{client_flags}"],  # noqa: S603 - fixed test argv
                             capture_output=True, text=True, timeout=10)
        return out.stdout.split() if out.returncode == 0 else []

    def sleeper(self, cwd: Path) -> None:
        self.sleepers.append(subprocess.Popen(["/bin/sleep", "60"], cwd=cwd))

    def config(self, **overrides: Any) -> dict[str, Any]:
        return {"tmux": TMUX, "work_root": str(self.work),
                "socket_globs": [f"{self.root}/omnigent-terminal-*/tmux.sock",
                                 f"{self.root}/tmux-*/*"], **overrides}

    @staticmethod
    def until(ok: Callable[[], bool], timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while not ok():
            if time.monotonic() > deadline:
                raise AssertionError("timed out")
            time.sleep(0.02)

    def close(self) -> None:
        for sleeper in self.sleepers:
            sleeper.kill()
            sleeper.wait()
        for sock in self.sockets:
            subprocess.run([TMUX, "-S", str(sock), "kill-server"], capture_output=True,  # noqa: S603 - fixed test argv
                           timeout=10)
        shutil.rmtree(self.root, ignore_errors=True)


class Bridge:
    """The bridge under a 60x200 PTY (stdin and stdout), like the SDK's PTY exec gives it."""

    def __init__(self, box: Box, mode: str, run_id: str = RUN, session_id: str = SESSION,
                 **config: Any) -> None:
        self.master, slave = os.openpty()
        ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 60, 200, 0, 0))
        self.proc = subprocess.Popen(  # noqa: S603 - fixed test argv
            [sys.executable, "-I", "-c", RUNNER, str(BRIDGE_SRC), json.dumps(box.config(**config)),
             mode, run_id, session_id], stdin=slave, stdout=slave, stderr=subprocess.DEVNULL,
            start_new_session=True)
        os.close(slave)
        self.lines: queue.Queue[bytes | None] = queue.Queue()
        self.events: list[dict[str, Any]] = []
        self.output = b""
        self.hung_up = threading.Event()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        buf = b""
        while not self.hung_up.is_set():
            if not select.select([self.master], [], [], 0.05)[0]:
                continue
            try:
                chunk = os.read(self.master, 65536)
            except OSError:
                chunk = b""
            if not chunk:
                self.lines.put(None)
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self.lines.put(line.rstrip(b"\r"))
        self.lines.put(None)

    def hang_up(self) -> None:
        """Close the PTY's app end (the reader lets go of it first)."""
        self.hung_up.set()
        self.reader.join()
        os.close(self.master)
        self.master = -1

    def pump(self, until: Callable[[], bool], timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while not until():
            try:
                line = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise AssertionError(f"timed out; events {self.events}") from None
            if line is None:
                if until():
                    return
                raise AssertionError(f"bridge output ended; events {self.events}")
            if line.startswith(b"out "):
                self.output += base64.b64decode(line[4:], validate=True)
            elif line.startswith(b"evt "):
                self.events.append(json.loads(line[4:]))

    def event(self, name: str) -> dict[str, Any] | None:
        return next((e for e in self.events if e.get("event") == name), None)

    def ready(self) -> dict[str, Any]:
        self.pump(lambda: self.event("ready") is not None or self.event("refused") is not None)
        assert self.event("refused") is None, self.events
        return self.event("ready") or {}

    def send(self, line: bytes) -> None:
        os.write(self.master, line)

    def wait(self, timeout: float = 5.0) -> int:
        return self.proc.wait(timeout)

    def close(self) -> None:
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        if self.master >= 0:
            self.hung_up.set()
            self.reader.join()
            os.close(self.master)


@pytest.fixture
def box() -> Iterator[Box]:
    made = Box()
    yield made
    made.close()


@pytest.fixture
def bridges() -> Iterator[Callable[..., Bridge]]:
    opened: list[Bridge] = []

    def start(*args: Any, **kwargs: Any) -> Bridge:
        opened.append(Bridge(*args, **kwargs))
        return opened[-1]

    yield start
    for bridge in opened:
        bridge.close()


def test_view_seeds_and_streams_the_runs_pane_and_never_resizes_it(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    sock = box.omni_terminal()
    bridge = bridges(box, "view")
    ready = bridge.ready()
    assert (ready["mode"], ready["cols"], ready["rows"]) == ("view", 100, 30)
    bridge.pump(lambda: b"SEED-LINE" in bridge.output)
    box.tmux(sock, "send-keys", "-t", "main", "-l", "LIVE-OUTPUT")  # cat echoes it to the pane
    bridge.pump(lambda: b"LIVE-OUTPUT" in bridge.output)
    assert box.size(sock) == "100x30"  # a 200x60 PTY, and the pane keeps its own size
    assert len(box.clients(sock)) == 1
    bridge.send(b"bye\n")
    assert bridge.wait() == 0
    assert box.size(sock) == "100x30" and box.clients(sock) == []


def test_view_drops_every_input_frame(box: Box, bridges: Callable[..., Bridge]) -> None:
    sock = box.omni_terminal()
    bridge = bridges(box, "view")
    bridge.ready()
    bridge.send(b"in " + b"VIEW-TYPED\r".hex().encode() + b"\nVIEW-RAW\r\n\x03\n")
    bridge.send(b"ping\n")
    time.sleep(0.5)
    assert "VIEW-" not in box.screen(sock)
    assert bridge.proc.poll() is None


def test_control_types_literally_into_the_pane_and_never_reaches_tmux_keys(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    sock = box.omni_terminal()  # tmux's own C-b prefix is still bound here
    bridge = bridges(box, "control")
    assert bridge.ready()["mode"] == "control"
    keys = b"OWNER-TYPED" + b"\x02c" + b"\x02:"  # C-b c (new window), C-b : (command prompt)
    bridge.send(b"in " + keys.hex().encode() + b"\n")
    box.until(lambda: "OWNER-TYPED" in box.screen(sock))
    time.sleep(0.3)
    assert box.tmux(sock, "list-windows", "-a", "-F", "#{window_id}").split() == ["@0"]
    assert box.tmux(sock, "display-message", "-p", "#{session_windows}").strip() == "1"


def test_the_dead_man_timer_ends_the_bridge_when_pings_stop(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    sock = box.omni_terminal()
    bridge = bridges(box, "view", ping_timeout=0.5)
    bridge.ready()
    for _ in range(4):  # pings keep it alive well past its timeout
        bridge.send(b"ping\n")
        time.sleep(0.2)
    assert bridge.proc.poll() is None
    started = time.monotonic()
    assert bridge.wait(timeout=5) == 4
    assert time.monotonic() - started < 2.5
    bridge.pump(lambda: bridge.event("ended") is not None)
    assert bridge.event("ended") == {"event": "ended", "reason": "no_ping"}
    box.until(lambda: box.clients(sock) == [])


def test_stdin_closing_ends_the_bridge_and_its_tmux_client(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    sock = box.omni_terminal()
    bridge = bridges(box, "view")
    bridge.ready()
    box.until(lambda: len(box.clients(sock)) == 1)
    bridge.hang_up()  # the PTY's other end goes away
    bridge.wait(timeout=5)
    box.until(lambda: box.clients(sock) == [])


def _wrong_session(box: Box) -> None:
    box.omni_terminal(session_id="999")


def _wrong_run(box: Box) -> None:
    box.omni_terminal(run_id="run-b")


def _decoy(box: Box) -> None:
    box.omni_terminal()
    box.omni_terminal()  # another server with every mark of run-a's pane


@pytest.mark.parametrize(("setup", "kind"), [
    (_wrong_session, "no_pane"), (_wrong_run, "no_pane"), (_decoy, "ambiguous"),
])
def test_the_pane_lookup_needs_exactly_one_pane_with_the_runs_marks(
    box: Box, bridges: Callable[..., Bridge], setup: Callable[[Box], None], kind: str,
) -> None:
    setup(box)
    bridge = bridges(box, "view")
    assert bridge.wait() == 3
    bridge.pump(lambda: bridge.event("refused") is not None)
    assert bridge.event("refused")["kind"] == kind  # type: ignore[index]
    assert all(box.clients(s) == [] for s in box.sockets)


def _second_omni_run(box: Box) -> None:
    box.omni_terminal("run-b", "2191518998662207")


def _headless_run(box: Box) -> None:
    box.sleeper(box.repo("run-b"))  # a run with no pane: its processes work in its own dir


def _another_tmux(box: Box) -> None:
    sock = box.root / "tmux-1" / "default"  # e.g. a dev server the agent runs in tmux
    sock.parent.mkdir(mode=0o700)
    box.tmux(sock, "-f", "/dev/null", "new-session", "-d", "-s", "dev", "sleep 60")
    box.sockets.append(sock)


@pytest.mark.parametrize(("other", "kind"), [
    (_second_omni_run, "shared_sandbox"), (_headless_run, "shared_sandbox"),
    (_another_tmux, "other_terminal"),
])
def test_control_is_refused_while_another_run_is_active_and_view_still_works(
    box: Box, bridges: Callable[..., Bridge], other: Callable[[Box], None], kind: str,
) -> None:
    sock = box.omni_terminal()
    other(box)
    refused = bridges(box, "control")
    assert refused.wait() == 3
    refused.pump(lambda: refused.event("refused") is not None)
    assert refused.event("refused")["kind"] == kind  # type: ignore[index]
    assert box.clients(sock) == []
    viewer = bridges(box, "view")
    assert viewer.ready()["mode"] == "view"


def test_a_control_bridge_ends_once_another_run_joins_the_sandbox(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    box.omni_terminal()
    bridge = bridges(box, "control", recheck_seconds=0.3)
    bridge.ready()
    bridge.send(b"ping\n")
    box.sleeper(box.repo("run-b"))  # a reusable Sandbox took another run
    assert bridge.wait() == 3
    bridge.pump(lambda: bridge.event("ended") is not None)
    assert bridge.event("ended") == {"event": "ended", "reason": "shared_sandbox"}


def test_a_live_pane_detached_from_the_bridge_is_a_cut_not_an_exit(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    sock = box.omni_terminal()
    bridge = bridges(box, "view")
    bridge.ready()
    box.until(lambda: len(box.clients(sock)) == 1)
    box.tmux(sock, "detach-client", "-s", "main")
    assert bridge.wait() == 0
    bridge.pump(lambda: bridge.event("ended") is not None)
    assert bridge.event("ended") == {"event": "ended", "reason": "detached"}


def test_falling_behind_keeps_the_line_being_written_and_repaints(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("pf_term_bridge_unit", BRIDGE_SRC)
    assert spec is not None and spec.loader is not None
    bridge = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = bridge
    spec.loader.exec_module(bridge)
    read, write = os.pipe()
    out = bridge.Out(write)
    out.pane(b"x" * 200_000)  # 5 lines of up to 64 KiB of base64
    out.write_some()  # fills the pipe: the first line is half written
    out.drop_backlog()
    out.pane(b"REPAINT")
    got = bytearray()

    def drain_pipe() -> None:
        while chunk := os.read(read, 65536):
            got.extend(chunk)

    reader = threading.Thread(target=drain_pipe, daemon=True)
    reader.start()
    out.drain(5)
    os.close(write)
    reader.join(5)
    lines = bytes(got).split(b"\n")
    assert lines[-1] == b""
    assert [base64.b64decode(line[4:], validate=True)[-7:] for line in lines[:-1]] == [
        b"x" * 7, b"REPAINT"]


def test_the_pane_ending_ends_the_bridge(box: Box, bridges: Callable[..., Bridge]) -> None:
    sock = box.omni_terminal(cmd="printf 'SEED-LINE\\n'; read -r _; exit 0")
    bridge = bridges(box, "view")
    bridge.ready()
    box.tmux(sock, "send-keys", "-t", "main", "Enter")  # Claude exits; its server goes
    assert bridge.wait() == 0
    bridge.pump(lambda: bridge.event("ended") is not None)
    assert bridge.event("ended") == {"event": "ended", "reason": "pane_exited"}


def test_the_pane_ending_before_the_seed_is_read_is_the_pane_ending_too(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    """The pane goes after the bridge attaches and before tmux runs its first commands, which
    then fail. A window outside the run's dir keeps the tmux server and the bridge's client."""
    sock = box.omni_terminal()
    box.tmux(sock, "new-window", "-d", "-c", "/", "exec sleep 60")
    pane = box.tmux(sock, "display-message", "-p", "-t", "main", "#{pane_id}").strip()
    box.tmux(sock, "set-hook", "-g", "client-attached", f"kill-pane -t {pane}")
    bridge = bridges(box, "view")
    assert bridge.wait() == 0
    bridge.pump(lambda: bridge.event("ended") is not None)
    assert bridge.event("ended") == {"event": "ended", "reason": "pane_exited"}


def test_bad_arguments_are_refused_before_any_tmux_call(
    box: Box, bridges: Callable[..., Bridge],
) -> None:
    sock = box.omni_terminal()
    bridge = bridges(box, "shell", RUN, SESSION)
    assert bridge.wait() == 2
    bridge.pump(lambda: bridge.event("refused") is not None)
    assert bridge.event("refused")["kind"] == "usage"  # type: ignore[index]
    assert box.clients(sock) == []
