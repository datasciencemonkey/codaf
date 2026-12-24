"""Where a run terminal's pane bytes come from (#351, the seam #348's relay reads).

``docs/superpowers/specs/2026-12-23-open-terminal-design.md``: one relay, one backend per socket.

* ``omni_attach`` (#348, the default): Omnigent's own attach for the run's session, on the owner's
  secure-code credential. Its ``ClientConnection`` already has the upstream shape below.
* ``sandbox_bridge`` (#351, ``codaf.terminal.sandbox_bridge``): ``pf-term-bridge`` over SDK PTY
  exec on the browser's OBO token, for when Omnigent is out of reach or the owner is signed out
  of secure code. View everywhere; Take control only in a Sandbox that holds just that run
  (owner decision 1, 2026-12-23).
* ``local_pty`` (parked, PR5).

**The upstream** is what ``TerminalRelay`` (#348, ``codaf.terminal.run_relay``) already reads
from Omnigent: ``async for`` over it gives ``bytes`` (pane output; anything else is the backend's
own and is dropped), then ``close_code`` says why it ended (``4404`` Claude's pane ended, the
code Omnigent uses; ``1000`` it was closed; ``None`` it was cut, so the relay reads the worker's
state), and ``await close()`` lets it go. ``send_input`` is the Take control path (#350,
``codaf.terminal.control``): it raises ``TerminalRefusedError("view_only")`` on a view. Both
backends open ``control`` on the same target: Omnigent's writable attach, or the bridge's
``control`` mode (refused while ``holds_other_runs``).

**Refusals** at open are ``TerminalRefusedError``, whose ``kind`` is one of the relay's close
kinds (``run_relay.CLOSES``: ``signed_out``, ``gone``, ``starting``, ``no_terminal``, ``exited``,
``unreachable``) or ``view_only`` (new: control asked in a Sandbox that holds other runs), with
plain words in ``reason`` (never a token).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

TerminalMode = Literal["view", "control"]
TerminalSource = Literal["omni_attach", "sandbox_bridge", "local_pty"]


@dataclass(frozen=True, slots=True)
class TerminalTarget:
    """The run's pane, as this install recorded it (never what the browser or the Sandbox names).

    ``host_id``/``session_id``: the newest attempt's ``omni_host_id``/``omni_session_id``.
    ``holds_other_runs``: another run is active in the same Sandbox, from the app's records
    (``bool(await reusable.active_run_ids(conn, sandbox_id) - {run_id})``). Nothing inside the
    Sandbox can tell runs apart for certain, so this is what keeps control off a shared one. It
    is read once, at open: a reusable Sandbox can take another run later, so the relay reads it
    again on its re-check and drops control (a control bridge also ends by itself within 5 s
    when it sees another run or terminal, ``BridgeStream.ended``).
    """

    run_id: str
    sandbox_id: str
    host_id: str | None
    session_id: str | None
    holds_other_runs: bool


class TerminalRefusedError(Exception):
    """The backend will not open (or type into) this pane; ``kind`` maps to a relay close."""

    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(f"{kind}: {reason}")
        self.kind = kind
        self.reason = reason


@runtime_checkable
class TerminalUpstream(Protocol):
    """One open pane, read by the relay. See the module docstring."""

    mode: TerminalMode
    close_code: int | None

    def __aiter__(self) -> AsyncIterator[bytes | str]: ...

    async def send_input(self, data: bytes) -> None: ...

    async def close(self) -> None: ...


class TerminalBackend(Protocol):
    """Opens the run's pane for one socket (built per socket, on that socket's credential)."""

    source: TerminalSource

    async def open(self, target: TerminalTarget, mode: TerminalMode) -> TerminalUpstream: ...
