"""The direct terminal (#351): a run's Claude pane through ``pf-term-bridge``, with no Omnigent.

Owner decision 1 (2026-12-23, ``docs/superpowers/specs/2026-12-23-open-terminal-design.md``):
when Omnigent is down or the owner is signed out of secure code, the terminal runs directly on
the Sandbox. ``SandboxBridgeBackend`` (``source = "sandbox_bridge"``) opens the root-owned bridge
the bootstrap installed (``worker_bootstrap/bin/pf_term_bridge.py``, protocol in its docstring)
over SDK PTY exec, on the **browser's OBO token** (the app's ``sandbox`` scope), and hands the
relay a ``TerminalUpstream`` (``codaf.terminal.backends``).

* **Credential.** ``OboTokenCredential`` holds the one OBO token the socket opened with, in app
  memory, until its ``exp``. It goes only into the SDK client's header. The exec's argv holds the
  bridge's sha256, its path, the mode and two ids; there are no exec ``envs``.
* **What runs.** ``/bin/sh -c LAUNCH_SH``: the bridge must be a root-owned regular file nobody
  else can write, with the sha256 of the bytes PartyFact installs, or it refuses (``outdated``)
  and nothing runs. Then ``exec /usr/bin/python3 -I`` on it. Changing a root-owned file needs
  root, which the hardened Sandbox has no way back to.
* **View everywhere, control only alone.** ``control`` is refused here, before any exec, when the
  app's records say another run is active in the Sandbox (``TerminalTarget.holds_other_runs``),
  and the bridge refuses it again unless it finds only this run inside.
* **Lifetime.** A ``ping`` every 5 s; the bridge exits 15 s after the last one. ``close()``
  sends ``bye``, waits briefly for the bridge to exit, then drops the stream. The SDK cannot stop
  a command, so a crash or a redeploy leaves the bridge to its dead-man timer. Re-authorising at
  the token's ``exp`` is the relay's (it closes with 4401 and the browser reconnects).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import queue
import re
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

from codaf.execution.omni import SESSION_ID_RE
from codaf.execution.sandbox_sdk import SandboxApiFactory, SdkSandboxClient
from codaf.execution.worker_bootstrap import files
from codaf.interfaces.credentials import (
    OBO_POLICY,
    BackgroundPolicy,
    CredentialKind,
    CredentialUnavailableError,
)
from codaf.interfaces.sandbox import (
    SandboxClientError,
    SandboxNotFoundError,
    SandboxNotRunningError,
)
from codaf.terminal.backends import (
    TerminalMode,
    TerminalRefusedError,
    TerminalSource,
    TerminalTarget,
)

logger = logging.getLogger(__name__)

PING_SECONDS = 5.0  # the bridge's dead-man timer is 15 s
READY_TIMEOUT_SECONDS = 20.0
CLOSE_WAIT_SECONDS = 3.0
# The exec's own terminal. The bridge never gives tmux a size, so this never reaches the pane.
PTY_COLS, PTY_ROWS = 80, 24
INPUT_CHUNK = 4096  # owner bytes per "in" line (8 KiB of hex)
LINE_MAX = 256 * 1024
BACKLOG_MAX = 4 * 1024 * 1024  # pane bytes the relay has not taken yet; past it the stream ends
WRITES_MAX = 64  # lines waiting for the SDK's stdin; past it input is refused, pings skipped
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
_REASON_RE = re.compile(r"^[a-z_]{1,32}$")

# $1 sha256, $2 the bridge, then the mode and ids. The `locked` test is the claude launcher's.
LAUNCH_SH = (
    'b="$2"; case "$(/usr/bin/stat -c "%u:%F:%A" "$b" 2>/dev/null)" in '
    '"0:regular file:"?????w*|"0:regular file:"????????w*) ok=0 ;; '
    '"0:regular file:"*) ok=1 ;; *) ok=0 ;; esac; '
    'if [ "$ok" != 1 ] || ! printf "%s  %s\\n" "$1" "$b" '
    "| /usr/bin/sha256sum --check --status --strict 2>/dev/null; then "
    "printf '%s\\n' 'evt {\"event\": \"refused\", \"kind\": \"outdated\"}'; exit 3; fi; "
    'shift 2; exec /usr/bin/python3 -I "$b" "$@"'
)

# What the bridge's refusals and endings are to the relay (``run_relay.CLOSES`` kinds)
_REFUSALS: dict[str, tuple[str, str]] = {
    "no_pane": ("exited", "Claude isn't running in the worker's pane. Message the worker to "
                          "start it."),
    "ambiguous": ("no_terminal", "More than one pane in this Sandbox claims to be this run's, "
                                 "so PartyFact shows neither."),
    "shared_sandbox": ("view_only", "Other runs are active in this Sandbox, so the direct "
                                    "terminal is view-only here."),
    "other_terminal": ("view_only", "Another terminal is running in this Sandbox, so the direct "
                                    "terminal is view-only here."),
    "outdated": ("no_terminal", "This Sandbox's terminal bridge is missing or from another "
                                "PartyFact version."),
}
_SHARED = _REFUSALS["shared_sandbox"]
_NO_SESSION = ("no_terminal", "This run's worker isn't an Omni session, so it has no terminal.")
_UNREACHABLE = ("unreachable", "The Sandbox can't be reached right now. Try again in a moment.")
_SILENT = ("unreachable", "The Sandbox's terminal bridge didn't answer.")
_SIGNED_OUT = ("signed_out", "Your browser sign-in expired. Reconnect to keep watching.")
_GONE = ("gone", "The run's Sandbox isn't running.")
_VIEW_ONLY = ("view_only", "This terminal is view-only.")
_STALLED = ("unreachable", "The Sandbox isn't taking input right now. Try again in a moment.")
CLOSE_CODES = {"pane_exited": 4404, "bye": 1000}  # anything else: cut, so the relay looks


def bridge_sha256() -> str:
    return hashlib.sha256(files.term_bridge_source()).hexdigest()


def bridge_argv(mode: TerminalMode, run_id: str, session_id: str) -> tuple[str, ...]:
    """The exec: the launcher, then the bridge with ids only."""
    if mode not in ("view", "control"):
        raise ValueError(f"unknown terminal mode {mode!r}")
    if not _RUN_ID_RE.fullmatch(run_id) or not SESSION_ID_RE.fullmatch(session_id):
        raise ValueError("unsafe run or session id")
    return ("/bin/sh", "-c", LAUNCH_SH, "pf-term-bridge", bridge_sha256(),
            files.TERM_BRIDGE_PATH, mode, run_id, session_id)


class OboTokenCredential:
    """``CredentialProvider`` over one browser socket's OBO token, until its ``exp`` (#351).

    In memory only, for the life of that socket; never logged (``repr`` omits it)."""

    def __init__(self, token: str, *, expires_at: float, clock: Any = time.time) -> None:
        self._token = token.strip()
        self._expires_at = float(expires_at)
        self._clock = clock

    def __repr__(self) -> str:
        return f"OboTokenCredential(expires_at={self._expires_at:.0f})"

    @property
    def kind(self) -> CredentialKind:
        return CredentialKind.OBO

    @property
    def policy(self) -> BackgroundPolicy:
        return OBO_POLICY

    async def is_available(self) -> bool:
        return bool(self._token) and self._clock() < self._expires_at

    async def access_token(self) -> str:
        if not await self.is_available():
            raise CredentialUnavailableError(self.kind, "EXPIRED")
        return self._token

    async def remaining_ttl_seconds(self) -> int:
        return max(0, int(self._expires_at - self._clock())) if self._token else 0


class BridgeStream:
    """One open bridge: the relay's upstream (``codaf.terminal.backends.TerminalUpstream``)."""

    def __init__(self, process: Any, mode: TerminalMode, *, ping_seconds: float) -> None:
        self._process = process
        self.mode = mode
        self.cols: int | None = None
        self.rows: int | None = None
        self.close_code: int | None = None
        self.ended: str | None = None  # the bridge's own word for how it ended
        self._loop = asyncio.get_running_loop()
        self._items: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self._backlog = 0
        self._lock = threading.Lock()
        self._closed = False
        self._stop = threading.Event()
        self._ping_seconds = ping_seconds
        self._pinger: asyncio.Task[None] | None = None
        # The SDK's stdin.write can block for good on a stalled stream: one daemon thread of the
        # stream's own does every write, so nothing else waits on it
        self._writes: queue.Queue[bytes | None] = queue.Queue(maxsize=WRITES_MAX)
        self._write_failed = False
        threading.Thread(target=self._read, name="pf-term-bridge-read", daemon=True).start()
        threading.Thread(target=self._writer, name="pf-term-bridge-write", daemon=True).start()

    # --- the reader thread ---------------------------------------------------------------

    def _post(self, item: tuple[str, Any]) -> None:
        with contextlib.suppress(RuntimeError):  # the loop is gone: nobody reads any more
            self._loop.call_soon_threadsafe(self._items.put_nowait, item)

    def _read(self) -> None:
        buf = b""
        try:
            while not self._stop.is_set():
                chunk = self._process.stdout.read1(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not self._line(line.rstrip(b"\r")):
                        return
                if len(buf) > LINE_MAX:
                    logger.warning("pf-term-bridge sent an over-long line")
                    return
        except Exception as exc:  # noqa: BLE001 - a cut stream ends the pane; type name only
            logger.info("pf-term-bridge stream ended: %s", type(exc).__name__)
        finally:
            self._post(("eof", None))

    def _line(self, line: bytes) -> bool:
        if line.startswith(b"out "):
            try:
                data = base64.b64decode(line[4:], validate=True)
            except ValueError:
                return True
            with self._lock:
                self._backlog += len(data)
                if self._backlog > BACKLOG_MAX:
                    logger.warning("pf-term-bridge output backlog exceeded; ending the stream")
                    return False
            self._post(("out", data))
        elif line.startswith(b"evt "):
            try:
                event = json.loads(line[4:])
            except ValueError:
                return True
            if isinstance(event, dict):
                self._post(("evt", event))
        return True  # anything else (the PTY's echo before the bridge set it raw) is noise

    # --- the relay's side ----------------------------------------------------------------

    async def ready(self) -> None:
        """Wait for the bridge's ``ready``; ``TerminalRefusedError`` for its refusal."""
        while True:
            kind, value = await self._items.get()
            if kind == "eof":
                raise TerminalRefusedError(*_SILENT)
            if kind != "evt":
                continue
            if value.get("event") == "ready":
                cols, rows = value.get("cols"), value.get("rows")
                self.cols = cols if isinstance(cols, int) else None
                self.rows = rows if isinstance(rows, int) else None
                self._pinger = asyncio.create_task(self._ping())
                return
            if value.get("event") == "refused":
                raise TerminalRefusedError(*_REFUSALS.get(str(value.get("kind")), _SILENT))

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            kind, value = await self._items.get()
            if kind == "out":
                with self._lock:
                    self._backlog -= len(value)
                yield value
            elif kind == "evt" and value.get("event") == "ended":
                reason = str(value.get("reason"))
                self.ended = reason if _REASON_RE.fullmatch(reason) else "unknown"
            elif kind == "eof":
                self.close_code = CLOSE_CODES.get(self.ended or "")
                return

    def _writer(self) -> None:
        while True:
            data = self._writes.get()
            if data is None:
                return
            try:
                self._process.stdin.write(data)
            except Exception as exc:  # noqa: BLE001 - the stream is gone; the reader reports it
                logger.info("pf-term-bridge input ended: %s", type(exc).__name__)
                self._write_failed = True
                return

    def _write(self, data: bytes) -> bool:
        """Queue one line for the bridge; False when the stream is not taking input."""
        if self._write_failed:
            return False
        try:
            self._writes.put_nowait(data)
        except queue.Full:
            return False
        return True

    async def _ping(self) -> None:
        while True:  # a ping that cannot go: the bridge's dead-man timer ends it
            await asyncio.sleep(self._ping_seconds)
            self._write(b"ping\n")

    async def send_input(self, data: bytes) -> None:
        """Take control (PR3): the owner's bytes, literally, to the run's pane only."""
        if self.mode != "control":
            raise TerminalRefusedError(*_VIEW_ONLY)
        lines = [b"in " + data[i:i + INPUT_CHUNK].hex().encode("ascii") + b"\n"
                 for i in range(0, len(data), INPUT_CHUNK)]
        if self._writes.maxsize - self._writes.qsize() < len(lines):
            raise TerminalRefusedError(*_STALLED)
        for line in lines:
            if not self._write(line):
                raise TerminalRefusedError(*_STALLED)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._pinger is not None:
            self._pinger.cancel()
            with contextlib.suppress(BaseException):
                await self._pinger
        if self._write(b"bye\n"):
            with contextlib.suppress(Exception):  # bounded: the SDK's wait takes a timeout
                await asyncio.to_thread(self._process.wait, CLOSE_WAIT_SECONDS)
                if self.close_code is None and self.ended is None:
                    self.close_code = 1000
        with contextlib.suppress(queue.Full):
            self._writes.put_nowait(None)
        self._stop.set()
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self._process.close)


class SandboxBridgeBackend:
    """``TerminalBackend`` for one socket, on that socket's OBO credential."""

    source: TerminalSource = "sandbox_bridge"

    def __init__(
        self, workspace_host: str, credential: OboTokenCredential | Any, *,
        api_factory: SandboxApiFactory | None = None, ping_seconds: float = PING_SECONDS,
        ready_timeout_seconds: float = READY_TIMEOUT_SECONDS,
        pty_size: tuple[int, int] = (PTY_COLS, PTY_ROWS),
    ) -> None:
        self._client = SdkSandboxClient(
            workspace_host=workspace_host, credential_provider=credential, api_factory=api_factory
        )
        self._ping_seconds = ping_seconds
        self._ready_timeout = ready_timeout_seconds
        self._pty_size = pty_size

    async def open(self, target: TerminalTarget, mode: TerminalMode) -> BridgeStream:
        if not target.session_id or not SESSION_ID_RE.fullmatch(target.session_id):
            raise TerminalRefusedError(*_NO_SESSION)
        if mode == "control" and target.holds_other_runs:
            raise TerminalRefusedError(*_SHARED)
        argv = bridge_argv(mode, target.run_id, target.session_id)
        cols, rows = self._pty_size
        try:
            process = await self._client.open_pty(target.sandbox_id, argv, cols=cols, rows=rows)
        except CredentialUnavailableError:
            raise TerminalRefusedError(*_SIGNED_OUT) from None
        except (SandboxNotFoundError, SandboxNotRunningError):
            raise TerminalRefusedError(*_GONE) from None
        except SandboxClientError as exc:
            logger.info("Direct terminal exec failed: %s", type(exc).__name__)
            raise TerminalRefusedError(*_UNREACHABLE) from None
        stream = BridgeStream(process, mode, ping_seconds=self._ping_seconds)
        try:
            async with asyncio.timeout(self._ready_timeout):  # not wait_for: see TerminalRelay
                await stream.ready()
        except BaseException as exc:
            await stream.close()
            if isinstance(exc, TimeoutError):
                raise TerminalRefusedError(*_SILENT) from None
            raise
        return stream
