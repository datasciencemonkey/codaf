#!/usr/bin/env python3
"""Spike #348: the Open terminal PR1 live gates (design 2026-12-23, "PR1 live gates").

Live on one workspace, with ONE ``pf-spike-term-*`` Sandbox (persistence off, deleted in
``finally``) and one Omni worker stood up by the #311 spike's production chain
(``open_chat_spike.Spike``: ``ug upgrade``, ``harden``, ``prepare_reused``, ``start_omni_host``,
``OmniSessions.open_session`` with the pinned agent). The owner's side, the app's role, uses the
profile's U2M token: the same shape as the stored secure-code token (open-chat-spike.md).

``--gate1``: only gate 1 (Omnigent's attach, read-only, on that token) as a bare probe, plus
the pane's size and tmux clients around it. It runs before the relay is built: if it fails, the
design changes.

Without it, all seven gates run against the backend itself, locally: the real app
(``create_main_app``, dev build with ``CODAF_ENABLE_RUN_TERMINAL=true``) under uvicorn on
127.0.0.1, on a real embedded Postgres holding the spike run and its attempt, with the
dispatcher's ``OmniSessions`` on the U2M stand-in and the real ``SdkSandboxClient``. A
``websockets`` client plays the browser (``Origin``, ``X-Forwarded-User`` and a JWT-shaped
stand-in for the OBO token, whose ``exp`` the route reads; dev mode verifies no JWKS).

Run (about 15 minutes; Isaac's DATABRICKS_WORKSPACE_ID names another workspace, #199):
    env -u DATABRICKS_WORKSPACE_ID uv run --no-sync python \\
        scripts/spikes/run_terminal_spike_348.py --idle-timeout 180

No token is printed, logged or written: tokens only go into request headers. Agent-written pane
text is never printed; only marker checks (yes/no) and byte counts are.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import secrets
import shutil
import signal
import socket
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "backend")]

import open_chat_spike as s311  # noqa: E402

SANDBOX_PREFIX = "pf-spike-term-"
TERMINAL_ID = "terminal_claude_main"
# The run's pane, found by its session id in Omnigent's own tmux option (one socket per runner
# terminal, #348 research): the window size, its clients (flags and size) and, when $2 is set,
# whether the pane's text holds that marker. Pane text itself is never printed.
PANE_PY = """
import glob, json, subprocess, sys
sid, marker = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
def tmux(sock, *args):
    r = subprocess.run(["/usr/bin/tmux", "-S", sock, *args], capture_output=True, text=True,
                       timeout=10)
    return r.returncode, r.stdout.strip()
out = {"sockets": 0, "found": False}
for sock in sorted(glob.glob("/tmp/omnigent-terminal-*/tmux.sock")):
    out["sockets"] += 1
    rc, link = tmux(sock, "show-options", "-gv", "@omnigent-conversation-link")
    if rc != 0 or ("/c/" + sid + "?") not in link:
        continue
    out["found"] = True
    out["dir"] = sock.split("/")[2]
    out["size"] = tmux(sock, "display", "-p", "-t", "main", "#{window_width}x#{window_height}")[1]
    rc, clients = tmux(sock, "list-clients", "-F",
                       "#{client_flags} #{client_width}x#{client_height} #{client_control_mode}")
    out["clients"] = [c for c in clients.splitlines() if c] if rc == 0 else ["rc=%d" % rc]
    if marker:
        out["marker_in_pane"] = marker in tmux(sock, "capture-pane", "-p", "-t", "main",
                                               "-S", "-200")[1]
print(json.dumps(out))
"""
# Claude exits on a second Ctrl-C (live, #348 research): the pane dies and Omnigent ends the
# attach with 4404. Sent straight to the run's own tmux socket (found as in PANE_PY).
CTRL_C_PY = """
import glob, subprocess, sys, time
sid = sys.argv[1]
for sock in sorted(glob.glob("/tmp/omnigent-terminal-*/tmux.sock")):
    r = subprocess.run(["/usr/bin/tmux", "-S", sock, "show-options", "-gv",
                        "@omnigent-conversation-link"], capture_output=True, text=True)
    if ("/c/" + sid + "?") in r.stdout:
        for _ in range(2):
            subprocess.run(["/usr/bin/tmux", "-S", sock, "send-keys", "-t", "main", "C-c"])
            time.sleep(0.6)
        print("sent")
        break
else:
    print("no pane")
"""
# The pane's visible screen as text (a JSON list of lines), for the render check only: it stays
# in memory and only the comparison's counts are reported.
SCREEN_PY = """
import glob, json, subprocess, sys
sid = sys.argv[1]
for sock in sorted(glob.glob("/tmp/omnigent-terminal-*/tmux.sock")):
    r = subprocess.run(["/usr/bin/tmux", "-S", sock, "show-options", "-gv",
                        "@omnigent-conversation-link"], capture_output=True, text=True)
    if ("/c/" + sid + "?") in r.stdout:
        out = subprocess.run(["/usr/bin/tmux", "-S", sock, "capture-pane", "-p", "-t", "main"],
                             capture_output=True, text=True).stdout
        print(json.dumps(out.split("\\n")))
        break
else:
    print("[]")
"""
OWNER = "spike-owner-348"


class Rig(s311.Spike):
    """The #311 spike's chain with one run, ``A``, in a ``pf-spike-term-*`` Sandbox."""

    def __init__(self, args: argparse.Namespace) -> None:
        s311.SANDBOX_PREFIX = SANDBOX_PREFIX  # create() and cleanup() read the module's prefix
        args.probe_reconnect = False
        super().__init__(args)
        tag = secrets.token_hex(4)
        self.box_run_id = f"pf-spike-term-{tag}-box"
        self.runs = {"A": self._run("A", tag)}

    def _run(self, label: str, tag: str) -> s311.Run:
        from codaf.execution.sandbox import WORK_ROOT
        from codaf.interfaces.worker import run_folder_path

        run_id = f"pf-spike-term-{tag}-{label.lower()}"
        return s311.Run(label, run_id, f"{WORK_ROOT}/{run_id}", run_folder_path(self.me, run_id),
                        f"partyfact/spike-348-{label.lower()}")

    @property
    def a(self) -> s311.Run:
        return self.runs["A"]

    async def stand_up(self) -> None:
        await self.create(idle_timeout=self.args.idle_timeout)
        await self.prepare()
        await self.versions()
        host = await self.start_host(self.a, self.sid)
        self.report["host"] = host
        if not host["online"]:
            raise RuntimeError("host A never came online")
        await self.sessions_open()

    async def pane(self, marker: str = "") -> dict[str, Any]:
        out = await self.py(PANE_PY, self.a.session_id, *((marker,) if marker else ()))
        return out if isinstance(out, dict) else {"raw": out}

    def attach_url(self, read_only: bool = True) -> str:
        return (self.host.replace("https://", "wss://", 1) + "/api/2.0/omnigent/v1/sessions/"
                f"{self.a.session_id}/resources/terminals/{TERMINAL_ID}/attach"
                f"?read_only={'true' if read_only else 'false'}")

    async def bare_attach(self, seconds: float) -> dict[str, Any]:
        """Gate 1's probe: Omnigent's attach, read-only, sending nothing at all."""
        import websockets

        headers = {
            "Authorization": "Bearer " + await self.creds.access_token(),
            "X-Databricks-Org-Id": self.wsid,
            "X-Databricks-Omnigent-Slice-Key": self.a.host_id,
        }
        res: dict[str, Any] = {}
        t = time.monotonic()
        try:
            async with websockets.connect(self.attach_url(), additional_headers=headers,
                                          max_size=8 << 20, open_timeout=20) as ws:
                res["open_s"] = round(time.monotonic() - t, 2)
                texts: list[str] = []
                sizes: list[int] = []
                first: float | None = None
                seed = b""
                while time.monotonic() - t < seconds:
                    try:
                        msg = await asyncio.wait_for(ws.recv(), timeout=0.5)
                    except TimeoutError:
                        continue
                    if isinstance(msg, bytes):
                        sizes.append(len(msg))
                        first = first or round(time.monotonic() - t, 2)
                        if len(seed) < 65536:
                            seed += msg[:65536]
                    else:
                        texts.append(msg[:300])
                res["during"] = await self.pane()
                res.update(first_bytes_s=first, binary_frames=len(sizes), bytes=sum(sizes),
                           largest_frame=max(sizes, default=0), text_frames=texts[:6],
                           seed_has_escape=b"\x1b[" in seed,
                           seed_has_omnigent_status=b"Omnigent" in seed)
        except Exception as exc:  # noqa: BLE001 - the verdict records it
            res["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            res["after_s"] = round(time.monotonic() - t, 2)
        return res

    async def gate1(self) -> None:
        before = await self.pane()
        probe = await self.bare_attach(self.args.attach_seconds)
        await asyncio.sleep(10)
        after = await self.pane()
        self.report["gate1"] = {"before": before, "probe": probe, "after_10s": after}
        ok = "error" not in probe and probe.get("bytes", 0) > 0
        self.gate("1: the stored secure-code token (U2M stand-in) attaches read-only", ok,
                  self.report["gate1"])

    # -- the backend, locally ---------------------------------------------------------------

    async def backend_up(self) -> None:
        """The real app on a real embedded Postgres, serving on 127.0.0.1 (see the docstring)."""
        import pgserver
        import psycopg

        from codaf.app import create_main_app
        from codaf.config import load_settings
        from codaf.db.migrations import run_migrations

        self.pg_dir = tempfile.mkdtemp(prefix="pf348_pg_")
        self.pg = pgserver.get_server(self.pg_dir, cleanup_mode="stop")
        self.db = await psycopg.AsyncConnection.connect(self.pg.get_uri(), autocommit=True)
        await run_migrations(self.db)
        a = self.a
        await self.db.execute(
            "INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)"
            " VALUES ('f348', 't1', %s, %s, 'spike 348', '{}'::jsonb)", (OWNER, OWNER))
        await self.db.execute(
            "INSERT INTO codaf.runs (run_id, team_id, launched_by, factory_id, issue_number,"
            " attempt, target, harness, state, started_at, last_event_at)"
            " VALUES (%s, 't1', %s, 'f348', 348, 1, 'sandbox', 'claude', 'running', NOW(), NOW())",
            (a.run_id, OWNER))
        await self.db.execute(
            "INSERT INTO codaf.sandbox_attempts (sandbox_id, sandbox_name, run_id, attempt_id,"
            " team_id, launched_by, factory_id, state, launched_at, omni_host_id, omni_session_id)"
            " VALUES (%s, %s, %s, 'att-348', 't1', %s, 'f348', 'launched', NOW(), %s, %s)",
            (self.sid, self.pending_name or self.sid, a.run_id, OWNER, a.host_id, a.session_id))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        settings = load_settings({
            "CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER, "CODAF_BUILD_VARIANT": "dev",
            "CODAF_ENABLE_RUN_TERMINAL": "true",
            "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{self.port}",
        })
        self.app = create_main_app(settings=settings)
        self.app.state.db_conn = self.db
        self.owner = ToggleCredentials(self.creds)
        from codaf.execution.omni import OmniSessions

        self.app.state.worker = SimpleNamespace(
            _target_resolver=SimpleNamespace(
                omni_sessions=OmniSessions(self.host, self.wsid, self.owner), client=self.client,
                workspace_host=self.host),
            wake=lambda: None)
        await self.serve()

    async def serve(self) -> None:
        import uvicorn

        self.server = uvicorn.Server(uvicorn.Config(
            self.app, host="127.0.0.1", port=self.port, log_level="warning",
            timeout_graceful_shutdown=3))
        self.server_task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.05)

    async def unserve(self) -> None:
        self.server.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.server_task, 15)

    async def backend_down(self) -> None:
        with contextlib.suppress(Exception):
            await self.unserve()
        with contextlib.suppress(Exception):
            await self.db.close()
        with contextlib.suppress(Exception):
            self.pg.cleanup()
        shutil.rmtree(getattr(self, "pg_dir", ""), ignore_errors=True)

    async def view(self, *, exp_in: float = 3600, origin: str | None = "app",
                   token: str | None = None) -> Viewer:
        return await Viewer.open(self, exp_in=exp_in, origin=origin, token=token)

    async def fallback_check(self) -> None:
        """#355's direct path behind the same route: signed out of secure code, the route picks
        the bridge, on the socket's own token (here the U2M token stands in for OBO: dev mode
        verifies no JWKS, and the SDK exec needs a real one; it goes only into headers)."""
        await self.backend_up()
        try:
            token = await self.creds.access_token()
            on = await self.view(token=token)
            await asyncio.sleep(3)
            omni_source, omni_bytes = (on.open_frame or {}).get("source"), on.bytes
            await on.close()
            self.owner.signed_in = False
            v = await self.view(token=token)
            await asyncio.sleep(4)
            res = {"signed_in": {"source": omni_source, "bytes": omni_bytes},
                   "signed_out": {"source": (v.open_frame or {}).get("source"),
                                  "bytes": v.bytes, "close": v.close_code,
                                  "kind": v.closed_kind, "size": (await self.pane()).get("size")}}
            await v.close()
            self.owner.signed_in = True
        finally:
            await self.backend_down()
        self.report["fallback_check"] = res
        self.gate("selection: Omni's attach signed in; the direct bridge signed out",
                  omni_source == "omni_attach" and omni_bytes > 0
                  and res["signed_out"]["source"] == "sandbox_bridge"
                  and res["signed_out"]["bytes"] > 0, res)

    # -- the gates -------------------------------------------------------------------------

    async def gates_1_2_3(self) -> None:
        before = await self.pane()
        v = await self.view()
        await asyncio.sleep(5)
        during = await self.pane()
        seed_ok = v.bytes > 0 and b"\x1b[" in v.seed
        markers = {m: (m.encode() in v.seed, (await self.pane(m)).get("marker_in_pane"))
                   for m in ("bypass permissions", "Omnigent", "claude")}
        await v.close()
        closed_at = time.monotonic()
        await asyncio.sleep(10)
        after = await self.pane()
        self.report["gates_1_2_3"] = {
            "open": v.open_frame, "open_s": v.open_s, "first_bytes_s": v.first_bytes_s,
            "bytes": v.bytes, "frames": v.frames_by_event, "max_frame": v.max_frame,
            "markers_seed_vs_pane": markers, "before": before, "during": during,
            "after_10s": after, "seconds_after_close": round(time.monotonic() - closed_at, 1),
        }
        self.gate("1: the app's stored secure-code token (U2M stand-in) attaches read-only",
                  v.open_frame is not None and v.bytes > 0
                  and (v.open_frame or {}).get("mode") == "view",
                  {k: self.report["gates_1_2_3"][k] for k in ("open", "open_s", "bytes")})
        self.gate("2: with no resize frame the pane stays 80x24 and the seed renders",
                  before.get("size") == during.get("size") == after.get("size") == "80x24"
                  and seed_ok and v.max_frame <= 65536,
                  {"sizes": [before.get("size"), during.get("size"), after.get("size")],
                   "seed_bytes": v.bytes, "markers_seed_vs_pane": markers})
        self.gate("3: list-clients is empty 10 s after the relay closes",
                  during.get("clients") not in (None, []) and after.get("clients") == [],
                  {"during": during.get("clients"), "after_10s": after.get("clients")})

    async def gate_7(self) -> None:
        refused = {}
        for label, origin in (("foreign", "https://evil.example"), ("missing", None)):
            try:
                v = await self.view(origin=origin)
                refused[label] = {"opened": True, "close": v.close_code}
                await v.close()
            except Exception as exc:  # noqa: BLE001 - the refusal is the expected outcome
                refused[label] = {"opened": False, "error": f"{type(exc).__name__}: "
                                  f"{str(exc)[:120]}"}
        marker = f"PF348-TYPED-{secrets.token_hex(3)}"
        v = await self.view()
        await v.ws.send(marker + "\r")
        await v.ws.send((marker + "-BIN\r").encode())
        await v.ws.send(json.dumps({"type": "resize", "cols": 150, "rows": 50}))
        await asyncio.sleep(4)
        pane = await self.pane(marker)
        still_open = v.close_code is None
        await v.close()
        res = {"refused": refused, "marker_in_pane": pane.get("marker_in_pane"),
               "size_after_input": pane.get("size"), "relay_still_open": still_open}
        self.report["gate_7"] = res
        self.gate("7: foreign Origin refused; view input never reaches the pane",
                  all("403" in r.get("error", "") for r in refused.values())
                  and pane.get("marker_in_pane") is False and pane.get("size") == "80x24", res)

    async def gate_6(self) -> None:
        t = time.monotonic()
        v = await self.view(exp_in=20)
        await v.wait_closed(60)
        expiry = {"close": v.close_code, "kind": v.closed_kind,
                  "after_s": round(time.monotonic() - t, 1), "closes_at": (v.open_frame or {})
                  .get("closes_at")}
        v = await self.view()
        await asyncio.sleep(2)
        self.owner.signed_in = False
        t = time.monotonic()
        await v.wait_closed(40)
        sign_out = {"close": v.close_code, "kind": v.closed_kind,
                    "after_s": round(time.monotonic() - t, 1)}
        self.owner.signed_in = True
        res = {"obo_exp": expiry, "sign_out": sign_out}
        self.report["gate_6"] = res
        self.gate("6: the socket closes at OBO exp and on sign-out",
                  expiry["close"] == 4401 and 19 <= expiry["after_s"] <= 23
                  and sign_out["close"] == 4403 and sign_out["after_s"] <= 16.5, res)

    async def reopen(self, timeout: float = 120) -> tuple[Viewer | None, list[Any]]:
        """Reconnect as the browser does after a ``starting``/``exited`` close: post a message
        first when Claude is gone (a message relaunches it), then retry with a pause."""
        tries: list[Any] = []
        t = time.monotonic()
        while time.monotonic() - t < timeout:
            v = await self.view()
            if v.open_frame is not None and v.close_code is None:
                await asyncio.sleep(2)
                if v.bytes > 0:
                    return v, tries
            tries.append((round(time.monotonic() - t, 1), v.close_code, v.closed_kind))
            await v.close()
            await asyncio.sleep(3)
        return None, tries

    async def gate_5_relaunch_and_exit(self) -> None:
        a = self.a
        v = await self.view()
        await asyncio.sleep(2)
        t = time.monotonic()
        ended = await self.py(s311.END_RUNNER_PY, a.host_id, str(a.host_pid))
        await v.wait_closed(60)
        relaunch = {"ended": ended, "close": v.close_code, "kind": v.closed_kind,
                    "after_s": round(time.monotonic() - t, 1)}
        relaunch["post"] = await self.post(a, "OBO")
        again, tries = await self.reopen()
        relaunch.update(reopened=again is not None, tries=tries,
                        seed_bytes=again.bytes if again else 0)
        if again is not None:
            await again.close()
        await self.wait_turn(a, timeout=240)
        v = await self.view()
        await asyncio.sleep(2)
        t = time.monotonic()
        sent = await self.py(CTRL_C_PY, a.session_id)
        await v.wait_closed(60)
        exit_ = {"ctrl_c": sent, "close": v.close_code, "kind": v.closed_kind,
                 "after_s": round(time.monotonic() - t, 1)}
        exit_["post"] = await self.post(a, "OBO")
        again, tries = await self.reopen()
        exit_.update(reopened=again is not None, tries=tries)
        if again is not None:
            await again.close()
        await self.wait_turn(a, timeout=240)
        res = {"relaunch": relaunch, "claude_exit": exit_}
        self.report["gate_5ab"] = res
        self.gate("5a: a runner relaunch closes 'starting' and the reconnect re-seeds",
                  relaunch["kind"] == "starting" and relaunch["reopened"], relaunch)
        self.gate("5b: Claude exiting closes 'exited' (Resume) and a message brings it back",
                  exit_["kind"] == "exited" and exit_["reopened"], exit_)

    async def restart_1012(self) -> None:
        v = await self.view()
        await asyncio.sleep(1)
        await self.unserve()
        await v.wait_closed(15)
        res = {"close": v.close_code}
        await self.serve()
        self.report["restart"] = res
        self.gate("edge: an app restart closes the socket with 1012", v.close_code == 1012, res)

    async def gate_4(self) -> None:
        """An idle attach, no exec at all, for the idle timeout plus two minutes."""
        v = await self.view()
        t = time.monotonic()
        hold = self.args.idle_timeout + 120
        samples = []
        while time.monotonic() - t < hold and v.close_code is None:
            info = await self.client.get(self.sid)  # a read; #311: reads do not keep it up
            samples.append((round(time.monotonic() - t), info.state.value if info else "GONE"))
            await asyncio.sleep(30)
        awake = all(state == "RUNNING" for _, state in samples) and v.close_code is None
        res = {"idle_timeout_s": self.args.idle_timeout, "held_s": round(time.monotonic() - t),
               "samples": samples, "relay_close": v.close_code, "relay_kind": v.closed_kind,
               "keeps_awake": awake}
        self.attached_for_delete = v if v.close_code is None else None
        if self.attached_for_delete is None:
            await v.close()
        self.report["gate_4"] = res
        self.gate("4: whether an idle attach keeps the Sandbox awake (measured)", True, res)

    async def gate_5_delete(self) -> None:
        v = getattr(self, "attached_for_delete", None)
        if v is None:
            info = await self.client.get(self.sid)
            self.report["gate_5c_before"] = info.state.value if info else "GONE"
            v = await self.view()
            if v.open_frame is None or v.close_code is not None:
                await self.client.delete(self.sid)
                self.gate("5c: deleting the Sandbox closes 'gone'", None, {
                    "note": "the pane was no longer attachable before the delete",
                    "refusal": v.closed_kind})
                return
        t = time.monotonic()
        await self.client.delete(self.sid)
        await v.wait_closed(120)
        res = {"close": v.close_code, "kind": v.closed_kind,
               "after_s": round(time.monotonic() - t, 1)}
        self.report["gate_5c"] = res
        self.gate("5c: deleting the Sandbox closes 'gone'", v.closed_kind == "gone", res)

    async def render_check(self) -> None:
        """Gate 2's "the seed renders": the relay's first bytes, drawn by a terminal emulator
        (pyte, from a throwaway venv on ``--pyte-path``) at 80x24, against the pane's own
        screen. Only line counts are reported."""
        sys.path.append(self.args.pyte_path)
        import pyte

        v = await self.view()
        await asyncio.sleep(5)
        seed = v.seed_all
        pane = await self.py(SCREEN_PY, self.a.session_id)
        size = (await self.pane()).get("size")
        await v.close()
        screen = pyte.Screen(80, 24)
        pyte.ByteStream(screen).feed(seed)
        drawn = [line.rstrip() for line in screen.display]
        want = [line.rstrip() for line in (pane if isinstance(pane, list) else [])][:24]
        want += [""] * (24 - len(want))
        same = sum(1 for a, b in zip(drawn, want, strict=True) if a == b)
        res = {"seed_bytes": len(seed), "pane_size": size, "lines_equal": same, "of": 24,
               "nonblank_pane_lines": sum(1 for line in want if line),
               "nonblank_equal": sum(1 for a, b in zip(drawn, want, strict=True) if a and a == b)}
        self.report["render_check"] = res
        self.gate("2 (render): the relayed seed draws the pane's own 80x24 screen",
                  size == "80x24" and same >= 23 and res["nonblank_equal"] > 0, res)

    async def all_gates(self) -> None:
        await self.backend_up()
        try:
            for name, phase in (("gates_1_2_3", self.gates_1_2_3), ("gate_7", self.gate_7),
                                ("gate_6", self.gate_6),
                                ("gate_5ab", self.gate_5_relaunch_and_exit),
                                ("restart", self.restart_1012), ("gate_4", self.gate_4),
                                ("gate_5c", self.gate_5_delete)):
                s311._log(f"phase {name}")
                await self.soft(name, phase())
        finally:
            await self.backend_down()

    async def run(self) -> int:  # type: ignore[override]
        try:
            await self.stand_up()
            if self.args.gate1:
                await self.gate1()
            elif self.args.fallback_check:
                await self.fallback_check()
            elif self.args.render_check:
                # gate 2's render check, then 5c on a Sandbox that is still running (the full
                # run's 5c followed gate 4, whose idle stop had already begun)
                await self.backend_up()
                try:
                    await self.soft("render_check", self.render_check())
                    self.attached_for_delete = None
                    await self.soft("gate_5c", self.gate_5_delete())
                finally:
                    await self.backend_down()
            else:
                await self.all_gates()
        except Exception as exc:
            self.report["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
            s311._log(f"ERROR {self.report['error']}")
        finally:
            await self.cleanup()
        failed = [g.name for g in self.gates if g.verdict == "FAIL"]
        s311._log(f"done: {len(self.gates)} gates, {len(failed)} failed")
        return 1 if failed or "error" in self.report else 0


class ToggleCredentials:
    """The stored secure-code credential's stand-in: the profile's U2M token, signed out on
    demand (gate 6)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.signed_in = True

    async def is_available(self) -> bool:
        return self.signed_in

    async def access_token(self) -> str:
        from codaf.interfaces.credentials import CredentialUnavailableError

        if not self.signed_in:
            raise CredentialUnavailableError("signed out")
        return await self._inner.access_token()


def obo_stand_in(exp: float) -> str:
    """A JWT-shaped stand-in for the browser's OBO token (unsigned: dev mode verifies none)."""
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'sub': OWNER, 'exp': int(exp)})}.unsigned"


class Viewer:
    """The browser: a WebSocket client of the local app, collecting what it is sent."""

    def __init__(self) -> None:
        self.ws: Any = None
        self.open_frame: dict[str, Any] | None = None
        self.frames_by_event: dict[str, int] = {}
        self.bytes = 0
        self.max_frame = 0
        self.seed = b""
        self.seed_all = b""
        self.open_s: float | None = None
        self.first_bytes_s: float | None = None
        self.close_code: int | None = None
        self.closed_kind: str | None = None
        self.done = asyncio.Event()

    @classmethod
    async def open(cls, rig: Rig, *, exp_in: float, origin: str | None,
                   token: str | None = None) -> Viewer:
        import websockets

        v = cls()
        headers = {"X-Forwarded-User": OWNER,
                   "X-Forwarded-Access-Token": token or obo_stand_in(time.time() + exp_in)}
        url = f"ws://127.0.0.1:{rig.port}/ws/runs/{rig.a.run_id}/terminal"
        allowed = f"http://127.0.0.1:{rig.port}"
        t = time.monotonic()
        v.ws = await websockets.connect(
            url, origin=(allowed if origin == "app" else origin), additional_headers=headers,
            max_size=None, open_timeout=20)
        v.t0 = t
        v.task = asyncio.create_task(v._read())
        with contextlib.suppress(TimeoutError):  # the open frame, or a refusal
            await asyncio.wait_for(v._opened(), 30)
        return v

    async def _opened(self) -> None:
        while self.open_frame is None and not self.done.is_set():
            await asyncio.sleep(0.05)

    async def _read(self) -> None:
        try:
            await self._frames()
        except Exception as exc:  # noqa: BLE001 - the close code says how it ended
            self.read_error = type(exc).__name__
        finally:
            self.close_code = self.ws.close_code
            self.done.set()

    async def _frames(self) -> None:
        async for msg in self.ws:
            if isinstance(msg, bytes):
                self.bytes += len(msg)
                self.max_frame = max(self.max_frame, len(msg))
                self.first_bytes_s = self.first_bytes_s or round(time.monotonic() - self.t0, 2)
                if len(self.seed) < 65536:
                    self.seed += msg
                if len(self.seed_all) < (1 << 20):
                    self.seed_all += msg
                continue
            data = json.loads(msg)
            event = data.get("event", "?")
            self.frames_by_event[event] = self.frames_by_event.get(event, 0) + 1
            if event == "terminal_open":
                self.open_frame = data["data"]
                self.open_s = round(time.monotonic() - self.t0, 2)
            elif event == "terminal_closed":
                self.closed_kind = data["data"]["kind"]

    async def wait_closed(self, timeout: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.done.wait(), timeout)

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self.ws.close()
        await self.wait_closed(10)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--profile", default="9cefok")
    parser.add_argument("--out", default=".factory/run-terminal-348")
    parser.add_argument("--workspace-id", default="7474645105283837", help="the ?o= workspace id")
    parser.add_argument("--host-timeout", type=float, default=90.0)
    parser.add_argument("--idle-timeout", type=int, default=1800)
    parser.add_argument("--attach-seconds", type=float, default=10.0)
    parser.add_argument("--gate1", action="store_true", help="only gate 1, before the relay")
    parser.add_argument("--fallback-check", action="store_true",
                        help="only the backend selection: Omni signed in, the bridge signed out")
    parser.add_argument("--render-check", action="store_true",
                        help="only gate 2's render check (needs --pyte-path)")
    parser.add_argument("--pyte-path", default="", help="site-packages holding pyte")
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
    raise SystemExit(main())
