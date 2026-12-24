#!/usr/bin/env python3
"""Live gates for #351, the direct terminal: ``pf-term-bridge`` on a real worker Sandbox.

One ``pf-spike-term-*`` Sandbox (persistence off, deleted in ``finally``), stood up by the #311
spike's production chain (``open_chat_spike.Spike``: ``ug upgrade``, ``harden`` once, which now
installs the bridge, ``prepare_reused`` per run, two Omni hosts, ``OmniSessions.open_session``),
so two Omni workers A and B share it as in #315. The app side is the production
``SandboxBridgeBackend`` on a token exchanged down to the ``sandbox`` scope alone. Gates:

1. The bridge is installed root-owned 0755 with the sha256 of PartyFact's source.
2. Control is refused in the shared Sandbox (by the bridge inside, and by the app before exec).
3. View in the shared Sandbox works and never resizes the pane: a sized client first sets it to
   100x30 (neither tmux's 80x24 control-client default nor the 200x60 exec PTY), and it stays.
4. No orphan: 10 s after a clean close the pane has no client and no bridge is left.
5. Dead man: a stream dropped without ``bye`` (as when the app dies) leaves a bridge that exits
   within its 15 s timer, on the Sandbox's tmux.
6. With B stopped (A alone), control types literally into A's Claude prompt and C-b c / C-b :
   open no window; Ctrl-U clears what was typed; the bridge's 5 s re-check keeps it open.

Run (about 8 minutes):
    uv run --no-sync python scripts/spikes/term_bridge_spike_351.py --out .factory/term-bridge-351

No token is printed, logged or written: tokens only go into SDK and request headers and the
token-exchange form body. Pane text is agent-written: only whether a marker is on screen is kept.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(Path(__file__).resolve().parent)]
os.environ.pop("DATABRICKS_WORKSPACE_ID", None)  # Isaac's, for another workspace (#337)

import open_chat_spike as ocs  # noqa: E402

ocs.SANDBOX_PREFIX = "pf-spike-term-"
MARK = "PF351-TYPED"
# Every Omnigent tmux server: its socket, conversation id, window size, windows and clients
PANES_SH = r"""
t=/usr/bin/tmux
for s in /tmp/omnigent-terminal-*/tmux.sock; do
  [ -S "$s" ] || continue
  $t -S "$s" list-sessions >/dev/null 2>&1 || continue
  conv=$($t -S "$s" show-options -gqv @omnigent-conversation-link 2>/dev/null)
  conv=${conv##*/c/}; conv=${conv%%\?*}
  size=$($t -S "$s" display-message -p -t main '#{window_width}x#{window_height}' 2>/dev/null)
  wins=$($t -S "$s" list-windows -a 2>/dev/null | wc -l)
  cl=$($t -S "$s" list-clients -F '#{client_flags}/#{client_width}x#{client_height}' \
       2>/dev/null | tr '\n' ';')
  printf '%s|%s|%s|%s|%s\n' "$s" "$conv" "$size" "$wins" "$cl"
done
"""
# [p]: the pattern never matches this shell's own command line
BRIDGES_SH = "/usr/bin/pgrep -f 'python3 -I /opt/partyfact/bin/[p]f-term-bridge' | /usr/bin/wc -l"
# A sized control client (as Omnigent's own viewer is after a resize frame) sets the pane to
# $2 and the size stays after it leaves (live, R1): a pane size no client gives by default
RESIZE_SH = (
    '(printf "refresh-client -C %s\\n" "$2"; sleep 1) '
    '| /usr/bin/tmux -S "$1" -C attach-session -t main >/dev/null 2>&1; '
    '/usr/bin/tmux -S "$1" display-message -p -t main "#{window_width}x#{window_height}"'
)
ON_SCREEN_SH = '/usr/bin/tmux -S "$1" capture-pane -p -t main | /usr/bin/grep -c -- "$2" || true'


class TermSpike(ocs.Spike):
    def _run(self, label: str, tag: str) -> ocs.Run:
        from codaf.execution.sandbox import WORK_ROOT
        from codaf.interfaces.worker import run_folder_path

        run_id = f"pf-spike-term-{tag}-{label.lower()}"
        return ocs.Run(label, run_id, f"{WORK_ROOT}/{run_id}", run_folder_path(self.me, run_id),
                       f"partyfact/spike-term-{label.lower()}")

    # -- helpers --

    async def sandbox_token(self) -> str:
        """The owner's token exchanged down to the ``sandbox`` scope alone (in memory only)."""
        import requests

        owner = await self.creds.access_token()
        resp = await asyncio.to_thread(requests.post, f"{self.host}/oidc/v1/token", data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": owner,
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "scope": "sandbox",
        }, timeout=30)
        if resp.status_code != 200:
            raise RuntimeError(f"token exchange HTTP {resp.status_code}")
        token = resp.json()["access_token"]
        self.report["bridge_token"] = ocs.jwt_claims(token)
        return token

    def backend(self, token: str, **kw: Any) -> Any:
        from codaf.terminal.sandbox_bridge import OboTokenCredential, SandboxBridgeBackend

        return SandboxBridgeBackend(
            self.host, OboTokenCredential(token, expires_at=time.time() + 3000), **kw)

    def target(self, run: ocs.Run, *, holds_other_runs: bool = False) -> Any:
        from codaf.terminal.backends import TerminalTarget

        return TerminalTarget(run_id=run.run_id, sandbox_id=self.sid, host_id=run.host_id,
                              session_id=run.session_id, holds_other_runs=holds_other_runs)

    async def panes(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for line in (await self.sh(PANES_SH))[1].splitlines():
            sock, conv, size, wins, clients = (line.split("|") + [""] * 5)[:5]
            out[conv] = {"sock": sock, "size": size, "windows": int(wins or 0),
                         "clients": [c for c in clients.split(";") if c]}
        return out

    async def pane(self, run: ocs.Run) -> dict[str, Any]:
        return (await self.panes()).get(run.session_id, {})

    async def bridges(self) -> int:
        return int((await self.sh(BRIDGES_SH))[1].strip() or 0)

    async def on_screen(self, run: ocs.Run, text: str) -> bool:
        sock = (await self.pane(run)).get("sock", "")
        return int((await self.sh(ON_SCREEN_SH, sock, text))[1].strip() or 0) > 0

    @staticmethod
    async def read_some(stream: Any, seconds: float) -> int:
        got = 0

        async def read() -> None:
            nonlocal got
            async for chunk in stream:
                got += len(chunk)

        try:
            await asyncio.wait_for(read(), seconds)
        except TimeoutError:
            pass
        return got

    # -- gates --

    async def gate_installed(self) -> None:
        from codaf.execution.worker_bootstrap import files
        from codaf.terminal.sandbox_bridge import bridge_sha256

        rc, out, _ = await self.sh('stat -c "%U:%G:%a" "$1"; sha256sum "$1" | cut -d" " -f1; '
                                   "/usr/bin/tmux -V", files.TERM_BRIDGE_PATH)
        owner, digest, version = (out.strip().splitlines() + ["", "", ""])[:3]
        self.report["tmux"] = version
        self.gate("1: pf-term-bridge is installed root-owned 0755 with PartyFact's sha256",
                  owner == "root:root:755" and digest == bridge_sha256(),
                  {"stat": owner, "sha_matches": digest == bridge_sha256(), "tmux": version})

    async def gate_shared(self, token: str) -> None:
        from codaf.terminal.backends import TerminalRefusedError

        a = self.runs["A"]
        before = await self.panes()
        kinds: dict[str, Any] = {}
        for label, holds in (("bridge", False), ("app", True)):
            t = time.monotonic()
            try:
                stream = await self.backend(token).open(self.target(a, holds_other_runs=holds),
                                                        "control")
            except TerminalRefusedError as exc:
                kinds[label] = {"kind": exc.kind, "s": round(time.monotonic() - t, 2)}
            else:
                kinds[label] = "OPENED"
                await stream.close()
        self.gate("2: control is refused in a shared Sandbox (bridge inside, app before exec)",
                  kinds.get("bridge", {}).get("kind") == "view_only"
                  and kinds.get("app", {}).get("kind") == "view_only",
                  {"refusals": kinds, "omni_terminals": len(before)})

    async def gate_view(self, token: str) -> None:
        a = self.runs["A"]
        resized = (await self.sh(RESIZE_SH, (await self.pane(a))["sock"], "100x30"))[1].strip()
        before = await self.pane(a)
        t = time.monotonic()
        stream = await self.backend(token, pty_size=(200, 60)).open(self.target(a), "view")
        opened = round(time.monotonic() - t, 2)
        got = await self.read_some(stream, 4.0)
        during = await self.pane(a)
        await stream.close()
        closed_at = time.monotonic()
        await asyncio.sleep(max(0.0, 10 - (time.monotonic() - closed_at)))
        after = await self.pane(a)
        left = await self.bridges()
        evidence = {"sized_client_set": resized, "open_s": opened, "pane_bytes": got,
                    "ready": [stream.cols, stream.rows],
                    "size_before": before.get("size"), "size_during": during.get("size"),
                    "size_after": after.get("size"), "clients_before": before.get("clients"),
                    "clients_during": during.get("clients"), "clients_10s_after": after.get(
                        "clients"), "bridges_10s_after": left, "close_code": stream.close_code}
        self.report["view"] = evidence
        self.gate("3: view in the shared Sandbox seeds the pane and never resizes it "
                  "(200x60 exec PTY)",
                  got > 0 and [stream.cols, stream.rows] == [100, 30]
                  and resized == before.get("size") == during.get("size") == after.get("size")
                  == "100x30",
                  evidence)
        self.gate("4: no orphan client or bridge 10 s after a clean close",
                  after.get("clients") == before.get("clients") and left == 0, evidence)

    async def gate_dead_man(self, token: str) -> None:
        a = self.runs["A"]
        stream = await self.backend(token).open(self.target(a), "view")
        await self.read_some(stream, 2.0)
        attached = await self.pane(a)
        # The app goes away: no bye, no more pings, the SDK stream dropped client side only
        assert stream._pinger is not None
        stream._pinger.cancel()
        stream._closed = True
        await asyncio.to_thread(stream._process.close)
        dropped = time.monotonic()
        samples: list[tuple[float, int, int]] = []
        while time.monotonic() - dropped < 45:
            count = await self.bridges()
            clients = len((await self.pane(a)).get("clients", []))
            samples.append((round(time.monotonic() - dropped, 1), count, clients))
            if count == 0 and clients == len(attached.get("clients", [])) - 1:
                break
            await asyncio.sleep(1.0)
        gone_after = samples[-1][0] if samples and samples[-1][1] == 0 else None
        evidence = {"clients_attached": attached.get("clients"), "samples": samples,
                    "bridge_gone_after_s": gone_after}
        self.report["dead_man"] = evidence
        self.gate("5: a dropped stream's bridge exits on its 15 s dead-man timer (tmux 3.4)",
                  gone_after is not None and 12 <= gone_after <= 22, evidence)

    async def gate_control_alone(self, token: str) -> None:
        from codaf.execution.reusable import run_end_argv

        a, b = self.runs["A"], self.runs["B"]
        stopped = await self.stop_run(b)
        # #315's production end of one run in a shared Sandbox: its tmux server too
        ended = await self.client.exec(self.sid, run_end_argv(b.run_id, b.host_id),
                                       timeout_seconds=40)
        stopped = {"stop_run": stopped, "run_end": ended.stdout.strip()[-40:]}
        await asyncio.sleep(2)
        left = await self.panes()
        before = await self.pane(a)
        evidence: dict[str, Any] = {"stop_b": stopped, "omni_terminals": len(left)}
        try:
            stream = await self.backend(token).open(self.target(a), "control")
        except Exception as exc:  # noqa: BLE001 - the gate reports it
            evidence["open"] = f"{type(exc).__name__}: {getattr(exc, 'kind', '')}"
            self.gate("6: control types literally into the run's pane in a single-run Sandbox",
                      False, evidence)
            return
        await stream.send_input(MARK.encode())
        await asyncio.sleep(1.5)
        typed = await self.on_screen(a, MARK)
        await stream.send_input(b"\x02c\x02:")  # C-b c (new window), C-b : (command prompt)
        await asyncio.sleep(1.0)
        windows = (await self.pane(a)).get("windows")
        await stream.send_input(b"\x15")  # Ctrl-U: clear the composer
        await asyncio.sleep(1.0)
        cleared = not await self.on_screen(a, MARK)
        during = await self.pane(a)
        await asyncio.sleep(7)  # past the bridge's 5 s re-check of "this run alone"
        still_open = bool((await self.pane(a)).get("clients")) and stream.ended is None
        await stream.close()
        evidence.update(still_open_after_recheck=still_open,
                        typed_on_screen=typed, windows_before=before.get("windows"),
                        windows_after_prefix_keys=windows, cleared_by_ctrl_u=cleared,
                        size_before=before.get("size"), size_during=during.get("size"))
        self.report["control"] = evidence
        self.gate("6: control types literally into the run's pane in a single-run Sandbox",
                  typed and windows == before.get("windows") == 1 and cleared and still_open
                  and before.get("size") == during.get("size"), evidence)

    async def drive(self) -> int:
        try:
            await self.create(idle_timeout=3600)
            await self.prepare()
            await self.versions()
            for label, run in self.runs.items():
                ch = f"{run.work}/omni-config"
                await self.py(ocs.CONFIG_HOME_PY, ch, "0")
                res = await self.start_host(run, f"{self.sid[:52]}-run-{label.lower()}",
                                            data_dir=f"{run.work}/omni-data", config_home=ch)
                if not res["online"]:
                    raise RuntimeError(f"host {label} never came online")
            await self.sessions_open()
            await self.gate_installed()
            token = await self.sandbox_token()
            await self.gate_shared(token)
            await self.gate_view(token)
            await self.gate_dead_man(token)
            await self.gate_control_alone(token)
            return 0 if all(g.verdict == "PASS" for g in self.gates) else 1
        except Exception as exc:  # noqa: BLE001 - reported, then the Sandbox is deleted
            self.report["error"] = f"{type(exc).__name__}: {str(exc)[:400]}"
            ocs._log(f"ERROR {self.report['error']}")
            return 2
        finally:
            await self.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--profile", default="9cefok")
    parser.add_argument("--out", default=".factory/term-bridge-351")
    parser.add_argument("--workspace-id", default="7474645105283837", help="the ?o= workspace id")
    args = parser.parse_args()
    args.host_timeout, args.probe_reconnect, args.probe_same_name = 120.0, False, False
    spike = TermSpike(args)
    spike.box_run_id = spike.box_run_id.replace("pf-spike-311-", "pf-spike-term-")

    async def guarded() -> int:
        task = asyncio.current_task()
        if task is not None:  # a killed background job still deletes the Sandbox
            for sig in (signal.SIGTERM, signal.SIGHUP):
                asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
        try:
            return await spike.drive()
        except asyncio.CancelledError:
            return 143

    try:
        code = asyncio.run(guarded())
    except KeyboardInterrupt:
        asyncio.run(spike.cleanup())
        return 130
    print(json.dumps([(g.name, g.verdict) for g in spike.gates], indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
