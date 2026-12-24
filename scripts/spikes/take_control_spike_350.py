#!/usr/bin/env python3
"""Spike #350: the Take control live gates (Open terminal PR3, backend).

Live on one workspace with ONE ``pf-spike-term-*`` Sandbox (persistence off, deleted in
``finally``) and one Omni worker, stood up by #348's rig (``run_terminal_spike_348.Rig``: the
#311 production chain). The backend runs locally, as in #348: the real app under uvicorn on
127.0.0.1 (dev build, ``CODAF_ENABLE_RUN_TERMINAL=true``) on a real embedded Postgres holding
the spike run and its attempt. The profile's U2M token stands in for the stored secure-code
token and, on the direct path, for the browser's OBO token (the SDK exec needs a real one); it
only goes into request headers. A ``websockets`` client plays the browser and ``httpx`` posts the
ticket with the app's CSRF header.

Gates:
1. Control types into Claude's pane only (the run's own session, no new tmux window, no resize).
2. A second writer is refused.
3. Hand back returns to view (input dropped again, Omnigent's client read-only again).
4. A held send is delivered after the turn ends.
5. Direct-path control is refused once a second run is present.

Run (about 10 minutes; Isaac's DATABRICKS_WORKSPACE_ID names another workspace, #199):
    env -u DATABRICKS_WORKSPACE_ID uv run --no-sync python scripts/spikes/take_control_spike_350.py

No token or ticket is printed, logged or written. Pane text is never printed: only marker checks.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import signal
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "backend")]

import open_chat_spike as s311  # noqa: E402
import run_terminal_spike_348 as s348  # noqa: E402

# The run's pane, as #348's PANE_PY finds it, plus its window and pane counts
WINDOWS_PY = s348.PANE_PY.replace(
    '    if marker:',
    '    out["windows"] = tmux(sock, "list-windows", "-a", "-F", "#{window_id}")[1].count("@")\n'
    '    out["panes"] = tmux(sock, "list-panes", "-a", "-F", "#{pane_id}")[1].count("%")\n'
    '    if marker:')
SLOW = ('Run this exact command with the Bash tool: python3 -c "import time; time.sleep(35)" . '
        "After it finishes, reply with the single word done-slow.")
HELD = ("Create a file named held350.txt in the current directory containing exactly the text "
        "held (no trailing newline). Then reply with the single word done-held.")


class Rig(s348.Rig):
    async def control_view(self, token: str | None = None) -> Controller:
        c = await Controller.open(self, exp_in=3600, origin="app", token=token)
        assert isinstance(c, Controller)
        return c

    async def ticket(self, socket_id: str) -> tuple[int, Any]:
        """The ticket POST, as the browser sends it (Origin, owner, CSRF header)."""
        import httpx

        from codaf.auth.middleware import issue_csrf_token

        headers = {"X-Forwarded-User": s348.OWNER, "Origin": f"http://127.0.0.1:{self.port}",
                   "X-Forwarded-Access-Token": s348.obo_stand_in(time.time() + 3600),
                   "X-CoDAF-CSRF": issue_csrf_token(self.app.state.settings.csrf_secret,
                                                    s348.OWNER)}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}") as client:
            resp = await client.post(f"/api/runs/{self.a.run_id}/terminal/control",
                                     headers=headers, json={"socket_id": socket_id})
        json_body = resp.headers.get("content-type", "").startswith("application/json")
        return resp.status_code, resp.json() if json_body else None

    async def take(self, c: Controller) -> dict[str, Any]:
        status, body = await self.ticket(c.socket_id)
        if status != 200:
            return {"ticket_status": status, "detail": (body or {}).get("detail")}
        t = time.monotonic()
        await c.send_json({"type": "take_control", "ticket": body["ticket"]})
        state = await c.wait_state(lambda s: s["reason"] in {"granted", "refused"}, 30)
        return {"ticket_status": status, "state": _brief(state),
                "granted_s": round(time.monotonic() - t, 2)}

    async def windows(self, marker: str = "") -> dict[str, Any]:
        out = await self.py(WINDOWS_PY, self.a.session_id, *((marker,) if marker else ()))
        return out if isinstance(out, dict) else {"raw": out}

    async def marker_soon(self, marker: str, seconds: float = 8) -> bool:
        t = time.monotonic()
        while time.monotonic() - t < seconds:
            if (await self.pane(marker)).get("marker_in_pane"):
                return True
            await asyncio.sleep(1)
        return False

    # -- the gates -------------------------------------------------------------------------

    async def gates_1_2_3(self) -> None:
        before = await self.windows()
        c = await self.control_view()
        await c.wait_state(lambda s: True, 30)
        took = await self.take(c)
        granted = (took.get("state") or {}).get("reason") == "granted"
        await asyncio.sleep(2)
        await c.send_bytes(b"PF350-TYPED")
        typed = await self.marker_soon("PF350-TYPED")
        await c.send_bytes(b"\x02c\x02:")  # tmux's default prefix, then c and :; typed literally
        await asyncio.sleep(2)
        during = await self.windows("PF350-TYPED")
        await c.send_bytes(b"\x15")  # Ctrl-U: clear Claude's composer
        await asyncio.sleep(2)
        cleared = not (await self.pane("PF350-TYPED")).get("marker_in_pane")
        self.report["gate1"] = {"take": took, "before": before, "during": during,
                                "typed_reached_pane": typed, "cleared": cleared}
        self.gate("1: control types into Claude's pane only", granted and typed
                  and during.get("windows") == before.get("windows") == 1
                  and during.get("panes") == 1 and during.get("size") == "80x24",
                  self.report["gate1"])

        second = await self.control_view()
        seen = await second.wait_state(lambda s: True, 30)
        status, body = await self.ticket(second.socket_id)
        self.report["gate2"] = {"second_state": _brief(seen), "ticket_status": status,
                                "detail": (body or {}).get("detail")}
        self.gate("2: a second writer is refused",
                  seen.get("writer") == "other" and seen.get("can_take_control") is False
                  and status == 409, self.report["gate2"])
        await second.close()

        await c.send_json({"type": "hand_back"})
        back = await c.wait_state(lambda s: s["mode"] == "view", 30)
        await asyncio.sleep(2)
        await c.send_bytes(b"PF350-AFTER")
        t, after = time.monotonic(), {}
        while time.monotonic() - t < 15:  # Omnigent's writable client goes within ~10 s
            await asyncio.sleep(2)
            after = await self.windows("PF350-AFTER")
            if after.get("clients") and all("ignore-size" in x for x in after["clients"]):
                break
        self.report["gate3"] = {"state": _brief(back), "after": after,
                                "read_only_client_after_s": round(time.monotonic() - t, 1)}
        self.gate("3: Hand back returns to view",
                  back.get("reason") == "handed_back" and after.get("marker_in_pane") is False
                  and bool(after.get("clients"))
                  and all("ignore-size" in x for x in after.get("clients", [])),
                  self.report["gate3"])
        self._c = c

    async def gate_4(self) -> None:
        from codaf.execution.codaf_wrapper import message_event

        c = self._c
        code, _ = await self.omni.call("POST", f"/v1/sessions/{self.a.session_id}/events",
                                       self.a.host_id, message_event(SLOW))
        busy_at = None
        t = time.monotonic()
        while time.monotonic() - t < 120:
            if str((await self.snapshot(self.a)).get("status")) in s311.BUSY:
                busy_at = round(time.monotonic() - t, 1)
                break
            await asyncio.sleep(1)
        took = await self.take(c)
        busy = await c.wait_state(lambda s: s["turn"] == "busy", 30)
        await c.send_bytes(HELD.encode() + b"\r")
        held = await c.wait_state(lambda s: s["reason"] == "held" and s["held_bytes"] > 0, 30)
        await asyncio.sleep(3)
        not_yet = not (await self.pane("held350.txt")).get("marker_in_pane")
        sent = await c.wait_state(lambda s: s["reason"] == "held_sent", 180)
        sent_at = time.monotonic()
        statuses: list[tuple[float, str]] = []  # did the held send start a turn?
        while time.monotonic() - sent_at < 20:
            status = str((await self.snapshot(self.a)).get("status"))
            if not statuses or statuses[-1][1] != status:
                statuses.append((round(time.monotonic() - sent_at, 1), status))
            await asyncio.sleep(1)
        content = ""
        while time.monotonic() - sent_at < 240:
            rc, out, _ = await self.sh('cat "$1" 2>/dev/null', f"{self.a.repo}/held350.txt")
            if rc == 0 and out.strip() == "held":
                content = "held"
                break
            await asyncio.sleep(3)
        self.report["gate4"] = {
            "post_http": code, "busy_after_s": busy_at, "take": took, "turn_busy": _brief(busy),
            "held": _brief(held), "not_in_pane_while_held": not_yet, "sent": _brief(sent),
            "statuses_after_send": statuses,
            "file_after_s": round(time.monotonic() - sent_at, 1) if content else None,
            "file": content,
        }
        self.gate("4: a held send is delivered after the turn ends",
                  bool(held) and not_yet and bool(sent) and content == "held",
                  self.report["gate4"])
        await c.send_json({"type": "hand_back"})
        await c.wait_state(lambda s: s["mode"] == "view", 30)
        await c.close()

    async def gate_5(self) -> None:
        token = await self.creds.access_token()
        self.owner.signed_in = False
        try:
            c = await self.control_view(token=token)
            first = await c.wait_state(lambda s: True, 30)
            source = (c.open_frame or {}).get("source")
            took = await self.take(c)
            await asyncio.sleep(2)
            await c.send_bytes(b"PF350-DIRECT")
            typed = await self.marker_soon("PF350-DIRECT")
            await c.send_bytes(b"\x15")
            await self.db.execute(  # a second run, active in the same Sandbox (the app's records)
                "INSERT INTO codaf.runs (run_id, team_id, launched_by, factory_id, issue_number,"
                " attempt, target, harness, state, started_at, last_event_at, sandbox_id)"
                " VALUES (%s, 't1', %s, 'f348', 351, 1, 'sandbox', 'claude', 'running', NOW(),"
                " NOW(), %s)", (self.a.run_id + "-2", s348.OWNER, self.sid))
            t = time.monotonic()
            dropped = await c.wait_state(lambda s: s["mode"] == "view", 40)
            dropped_s = round(time.monotonic() - t, 1)
            status, body = await self.ticket(c.socket_id)
            await c.close()
        finally:
            self.owner.signed_in = True
        self.report["gate5"] = {"source": source, "first": _brief(first), "take": took,
                                "typed_reached_pane": typed, "dropped": _brief(dropped),
                                "dropped_after_s": dropped_s, "ticket_status": status,
                                "detail": (body or {}).get("detail")}
        self.gate("5: direct-path control is refused once a second run is present",
                  source == "sandbox_bridge" and (took.get("state") or {}).get("reason") ==
                  "granted" and typed and dropped.get("reason") == "shared_sandbox"
                  and status == 409, self.report["gate5"])

    async def all_gates(self) -> None:
        await self.backend_up()
        try:
            for name, phase in (("gates_1_2_3", self.gates_1_2_3), ("gate_4", self.gate_4),
                                ("gate_5", self.gate_5)):
                s311._log(f"phase {name}")
                await self.soft(name, phase())
        finally:
            await self.backend_down()

    async def run(self) -> int:  # type: ignore[override]
        try:
            await self.stand_up()
            await self.all_gates()
        except Exception as exc:
            self.report["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
            s311._log(f"ERROR {self.report['error']}")
        finally:
            await self.cleanup()
        failed = [g.name for g in self.gates if g.verdict == "FAIL"]
        s311._log(f"done: {len(self.gates)} gates, {len(failed)} failed")
        return 1 if failed or "error" in self.report or len(self.gates) < 5 else 0


def _brief(state: dict[str, Any] | None) -> dict[str, Any]:
    keep = ("mode", "reason", "writer", "can_take_control", "blocked_reason", "turn",
            "held_bytes", "shared_sandbox", "message")
    return {k: (state or {}).get(k) for k in keep}


class Controller(s348.Viewer):
    """The browser in control: also keeps every ``terminal_control`` frame."""

    def __init__(self) -> None:
        super().__init__()
        self.states: list[dict[str, Any]] = []

    @property
    def socket_id(self) -> str:
        return str(self.states[0]["socket_id"]) if self.states else ""

    async def _frames(self) -> None:
        async for msg in self.ws:
            if isinstance(msg, bytes):
                self.bytes += len(msg)
                continue
            data = json.loads(msg)
            event = data.get("event", "?")
            self.frames_by_event[event] = self.frames_by_event.get(event, 0) + 1
            if event == "terminal_open":
                self.open_frame = data["data"]
            elif event == "terminal_control":
                self.states.append(data["data"])
            elif event == "terminal_closed":
                self.closed_kind = data["data"]["kind"]

    async def wait_state(self, ok: Any, timeout: float) -> dict[str, Any]:
        seen = len(self.states) - 1 if self.states else 0
        t = time.monotonic()
        while time.monotonic() - t < timeout and not self.done.is_set():
            for state in self.states[seen:]:
                if ok(state):
                    return state
            await asyncio.sleep(0.1)
        return {}

    async def send_json(self, obj: dict[str, Any]) -> None:
        await self.ws.send(json.dumps(obj))

    async def send_bytes(self, data: bytes) -> None:
        await self.ws.send(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--profile", default="9cefok")
    parser.add_argument("--out", default=".factory/take-control-350")
    parser.add_argument("--workspace-id", default="7474645105283837", help="the ?o= workspace id")
    parser.add_argument("--host-timeout", type=float, default=90.0)
    parser.add_argument("--idle-timeout", type=int, default=1800)
    args = parser.parse_args()
    rig = Rig(args)

    async def guarded() -> int:
        task = asyncio.current_task()
        if task is not None:  # a killed background job still deletes the Sandbox
            for sig in (signal.SIGTERM, signal.SIGHUP):
                asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
        try:
            return await rig.run()
        except asyncio.CancelledError:
            return 143

    try:
        return asyncio.run(guarded())
    except KeyboardInterrupt:
        asyncio.run(rig.cleanup())
        return 130


if __name__ == "__main__":
    with contextlib.suppress(BrokenPipeError):
        raise SystemExit(main())
